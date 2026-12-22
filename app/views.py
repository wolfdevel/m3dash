import hashlib
import json
import os
import secrets
import time

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template,
                   request, send_from_directory, session, url_for)

from werkzeug.security import safe_join

from . import epaper, extimg, render, widgets
from .auth import check_csrf, csrf_token, current_user, login_required, theme_for

bp = Blueprint("views", __name__)

_parsed = {}
_failed_logins = {}


def load_dashboard(slug=None, dash_id=None):
    row = current_app.store.dashboard_by_slug(slug) if slug else current_app.store.dashboard(dash_id)
    if row is None:
        abort(404)
    if not current_app.store.can_view(current_user(), row["id"]):
        abort(403)
    key = (row["id"], row["updated"])
    if key not in _parsed:
        _parsed[key] = widgets.parse(row["config"], current_app.cfg.MQTT_COMMAND_PREFIX)
    return row, _parsed[key]


@bp.app_context_processor
def inject():
    u = current_user()
    return {
        "user": u,
        "csrf_token": csrf_token,
        "image_src": widgets.image_src,
        "theme": theme_for(u),
        "nav": current_app.store.dashboards_for(u) if u else [],
    }


@bp.after_app_request
def no_cache(resp):
    if resp.mimetype in ("text/html", "application/json"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# --- Anmeldung -------------------------------------------------------------

@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        check_csrf()
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        fails = [t for t in _failed_logins.get(ip, []) if time.time() - t < 600]
        if len(fails) >= 10:
            flash("Zu viele Fehlversuche. Bitte in 10 Minuten erneut versuchen.", "error")
            return render_template("login.html"), 429
        u = current_app.store.check_login(request.form.get("username", "").strip(), request.form.get("password", ""))
        if u is None:
            _failed_logins[ip] = fails + [time.time()]
            flash("Benutzername oder Passwort falsch.", "error")
            return render_template("login.html"), 401
        _failed_logins.pop(ip, None)
        session.clear()
        session.permanent = bool(request.form.get("remember"))
        session["uid"] = u["id"]
        nxt = request.args.get("next", "")
        if not nxt.startswith("/") or nxt.startswith("//"):
            nxt = url_for("views.index")
        return redirect(nxt)
    return render_template("login.html")


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("views.login"))


# --- Dashboards ------------------------------------------------------------

@bp.route("/")
@login_required
def index():
    u = current_user()
    dashes = current_app.store.dashboards_for(u)
    if u["start_dashboard"]:
        for d in dashes:
            if d["id"] == u["start_dashboard"]:
                return redirect(url_for("views.dashboard", slug=d["slug"]))
    if len(dashes) == 1:
        return redirect(url_for("views.dashboard", slug=dashes[0]["slug"]))
    return render_template("index.html", dashboards=dashes)


@bp.route("/dashboards")
@login_required
def dashboards():
    """Übersicht aller freigegebenen Dashboards; Ziel des Burger-Symbols, wenn kein JavaScript läuft."""
    return render_template("index.html", dashboards=current_app.store.dashboards_for(current_user()))


@bp.route("/d/<slug>")
@login_required
def dashboard(slug):
    row, cfg = load_dashboard(slug=slug)
    if cfg.get("epaper") and not cfg["widgets"]:
        touchable = any(e["type"] in epaper.TOUCH for e in cfg["epaper"]["elements"])
        return render_template("epaper.html", dash=row, ep=cfg["epaper"], refresh=max(30, cfg["refresh"]),
                               touchable=touchable, now=widgets.clock_text(cfg), clock=cfg["clock"],
                               t=int(time.time()))
    th = theme_for(current_user())
    refresh = cfg["refresh"] * (3 if th == "eink" else 1)  # E-Ink: seltener, schont Akku und Display
    states = [widgets.state(current_app.sources, w, i, row["id"], th) for i, w in enumerate(cfg["widgets"])]
    return render_template("dashboard.html", dash=row, cfg=cfg, states=states, refresh=refresh,
                           chart_bucket=_chart_bucket(cfg), now=widgets.clock_text(cfg), clock=cfg["clock"],
                           can_act=current_user()["role"] in ("operator", "admin"),
                           flash=cfg["eink_flash"] if th == "eink" else 0)


def _chart_bucket(cfg):
    return int(time.time() // cfg["chart_refresh"])


@bp.route("/api/d/<slug>/state")
@login_required
def dashboard_state(slug):
    row, cfg = load_dashboard(slug=slug)
    out = {}
    th = theme_for(current_user())
    for i, w in enumerate(cfg["widgets"]):
        s = widgets.state(current_app.sources, w, i, row["id"], th)
        if s is not None:
            out[str(i)] = s
    return jsonify({"w": out, "now": widgets.clock_text(cfg), "cb": _chart_bucket(cfg),
                    "mqtt": current_app.mqtt.connected})


@bp.route("/d/<slug>/action/<int:idx>", methods=["POST"])
@login_required
def action(slug, idx):
    check_csrf()
    u = current_user()
    if u["role"] not in ("operator", "admin"):
        abort(403)
    row, cfg = load_dashboard(slug=slug)
    if idx >= len(cfg["widgets"]):
        abort(404)
    w = cfg["widgets"][idx]
    if w["type"] not in ("switch", "button"):
        abort(400)
    ok, msg = _send(w, u["username"])
    if request.form.get("ajax"):
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 503)
    flash(msg, "message" if ok else "error")
    return redirect(url_for("views.dashboard", slug=slug))


def _send(w, username):
    """Schalter umschalten bzw. Taste auslösen (Widget oder E-Paper-Element). Liefert (ok, Meldung)."""
    if w["type"] == "switch":
        val, _ = widgets.raw_value(current_app.sources, w)
        payload = w["payload_off"] if widgets.is_on(w, val) else w["payload_on"]
    else:
        payload = w["payload"]
    if not isinstance(payload, str):
        payload = json.dumps(payload, ensure_ascii=False)
    if not widgets.publish_allowed(w["command_topic"], current_app.cfg.MQTT_PUBLISH_ALLOW):
        abort(403, "Dieses Topic ist zum Senden nicht freigegeben.")
    # Gesendet wird über den Broker des Widgets, bei FHEM-Quellen über den Standard-Broker "mqtt"
    broker = current_app.sources.get(w["source"])
    if broker is None or broker.kind != "mqtt":
        broker = current_app.sources.mqtt
    ok = broker.connected and broker.publish(
        w["command_topic"], payload, retain=w["retain"], qos=w["qos"])
    current_app.store.log_action(username, w["command_topic"], payload if ok else payload + "  [FEHLER]")
    msg = "Gesendet: %s" % (w["label"] or w["command_topic"]) if ok else "Senden fehlgeschlagen (MQTT nicht verbunden)"
    return ok, msg


# --- Bilder ----------------------------------------------------------------

def _img_theme():
    # Das Theme steht in der Bild-URL, damit der Browser-Cache bei einem Wechsel nicht alte Bilder zeigt
    th = request.args.get("th")
    return th if th in render.THEMES else theme_for(current_user())


def _png(data, max_age):
    resp = Response(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "private, max-age=%d" % max_age
    return resp


@bp.route("/img/gauge/<int:dash_id>/<int:idx>.png")
@login_required
def gauge_png(dash_id, idx):
    row, cfg = load_dashboard(dash_id=dash_id)
    if idx >= len(cfg["widgets"]) or cfg["widgets"][idx]["type"] != "gauge":
        abort(404)
    w = cfg["widgets"][idx]
    try:
        v = float(request.args.get("v"))
    except (TypeError, ValueError):
        v = None
    width = int((160 + 80 * min(w["width"], 2)) * widgets.GAUGE_SCALE[w["size"]])
    return _png(render.gauge(v, w, _img_theme(), width=width), 86400)


@bp.route("/img/chart/<int:dash_id>/<int:idx>.png")
@login_required
def chart_png(dash_id, idx):
    row, cfg = load_dashboard(dash_id=dash_id)
    if idx >= len(cfg["widgets"]) or cfg["widgets"][idx]["type"] != "chart":
        abort(404)
    w = cfg["widgets"][idx]
    try:
        width = max(200, min(1600, int(request.args.get("w", 0)) or 300 * w["width"]))
    except ValueError:
        width = 300 * w["width"]
    key = (dash_id, row["updated"], idx)
    png = render.chart(lambda: _load_series(w), w, _img_theme(), width=width, height=w["height"],
                       cache_key=key, ttl=current_app.cfg.CHART_CACHE_SECONDS)
    return _png(png, current_app.cfg.CHART_CACHE_SECONDS)


@bp.route("/img/ext/<int:dash_id>/<int:idx>")
@login_required
def image_proxy(dash_id, idx):
    """Widget "image" mit "proxy": true. Der Server lädt das Bild, bringt es auf img_width × img_height und
    liefert es für E-Ink in Graustufen. Die Bildadresse (ggf. mit Zugangsdaten) sieht der Browser nie."""
    row, cfg = load_dashboard(dash_id=dash_id)
    if idx >= len(cfg["widgets"]) or cfg["widgets"][idx]["type"] != "image":
        abort(404)
    w = cfg["widgets"][idx]
    if not w["proxy"]:
        abort(404)
    th = _img_theme()
    ttl = w["refresh"] or 300
    try:
        img = extimg.load(w["url"], os.path.join(current_app.cfg.DATA_DIR, "icons"), ttl, w["verify_tls"])
        if not (w["img_width"] or w["img_height"]) and max(img.size) > 1600:
            img.thumbnail((1600, 1600))
        bg = render.THEMES[th]["bg"]
        rgb = tuple(int(bg[k:k + 2], 16) for k in (1, 3, 5))
        img = extimg.fit(img, w["img_width"], w["img_height"], w["fit"], rgb + (0,))
        data, mime = extimg.encode(img, gray=(th == "eink"), bg=rgb)
    except Exception as e:
        current_app.logger.warning("Bild-Widget %d/%d: %s", dash_id, idx, e)
        abort(502)
    resp = Response(data, mimetype=mime)
    resp.headers["Cache-Control"] = "private, max-age=%d" % min(ttl, 3600)
    return resp


def _load_series(w):
    """Verläufe eines Diagramms aus der FHEM-Datenbank: [(label, punkte, fehler, serien_config), ...]"""
    db = current_app.sources.get(w["source"])
    data = []
    for s in w["series"]:
        try:
            if db is None or db.kind != "fhemdb":
                raise RuntimeError("Quelle '%s' ist keine FHEM-Datenbank" % w["source"])
            pts = db.series(s["source"], s.get("hours", w["hours"]), s.get("query"), s.get("map"),
                            current_app.cfg.HISTORY_MAX_POINTS)
            data.append((s.get("label", s["source"]), pts, "", s))
        except Exception as e:
            current_app.logger.warning("Historie für %s: %s", s["source"], e)
            data.append((s.get("label", s["source"]), [], "Historie nicht verfügbar", s))
    return data


# --- E-Paper (ESP32) ---------------------------------------------------------

_EPAPER_MIME = {"bmp": "image/bmp", "png": "image/png", "bin": "application/octet-stream"}


def _epaper(slug):
    """(Dashboard-Zeile, epaper-Block, mit gültigem Token?) oder 404."""
    row = current_app.store.dashboard_by_slug(slug)
    if row is None:
        abort(404)
    key = (row["id"], row["updated"])
    if key not in _parsed:
        _parsed[key] = widgets.parse(row["config"], current_app.cfg.MQTT_COMMAND_PREFIX)
    cfg = _parsed[key]
    ep = cfg.get("epaper")
    if not ep:
        abort(404)
    token = request.args.get("token", "")
    return row, ep, bool(ep["token"] and token and secrets.compare_digest(token, ep["token"]))


def _device_status(slug, ep):
    """Geräte (z.B. Kindle) hängen beim Bildabruf ihren Akkustand an: &batt=0..100 und optional &charging=0|1.
    Weitergegeben wird er per MQTT (retained) an "battery_topic"/"charging_topic" aus dem Block "epaper",
    ohne Angabe an <Präfix><kurzname>/battery bzw. /charging. Ungültige Werte
    werden ignoriert, und ein Fehler beim Senden verhindert nie das Bild."""
    status = {}
    batt = request.args.get("batt", type=int)
    if batt is not None and 0 <= batt <= 100:
        status["battery"] = str(batt)
    if request.args.get("charging") in ("0", "1"):
        status["charging"] = request.args["charging"]
    broker = current_app.sources.mqtt
    if not status or broker is None or not broker.connected:
        return
    for name, value in status.items():
        topic = ep[name + "_topic"] or "%s%s/%s" % (current_app.cfg.MQTT_COMMAND_PREFIX, slug, name)
        if widgets.publish_allowed(topic, current_app.cfg.MQTT_PUBLISH_ALLOW):
            try:
                broker.publish(topic, value, retain=True)
            except Exception as ex:
                current_app.logger.warning("Gerätestatus %s: %s", topic, ex)


@bp.route("/epaper/<slug>.<fmt>")
def epaper_image(slug, fmt):
    """Dashboard mit "epaper"-Block als Schwarz-Weiß-Bild. Ohne Anmeldung nur mit ?token=... aus der
    Konfiguration (für den ESP32), angemeldet geht es immer (Vorschau)."""
    if fmt not in _EPAPER_MIME:
        abort(404)
    row, ep, token_ok = _epaper(slug)
    if not token_ok:
        u = current_user()
        if u is None:
            abort(403)
        if not current_app.store.can_view(u, row["id"]):
            abort(403)
    if token_ok:
        _device_status(slug, ep)
    ttl = current_app.cfg.CHART_CACHE_SECONDS
    charts = {}
    for i, e in enumerate(ep["elements"]):
        if e["type"] == "chart":
            charts[i] = render._cached(("ep", row["id"], row["updated"], i), ttl,
                                       lambda e=e: [(s, pts) for _, pts, _, s in _load_series(e)])
    img = epaper.render(ep, current_app.sources, os.path.join(current_app.cfg.DATA_DIR, "icons"), charts)
    data = epaper.encode(img, fmt)
    etag = hashlib.md5(data).hexdigest()[:16]
    # Der ESP32 kann If-None-Match mitschicken: 304 = Bild unverändert, Display nicht neu zeichnen
    if request.headers.get("If-None-Match", "").strip('"') == etag:
        resp = Response(status=304)
    else:
        resp = Response(data, mimetype=_EPAPER_MIME[fmt])
    resp.headers["ETag"] = '"%s"' % etag
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Image-Size"] = "%dx%d" % img.size
    return resp


@bp.route("/epaper/<slug>/touch", methods=["POST"])
def epaper_touch(slug):
    """Antippen auf dem Touch-Display: x/y wie auf dem Display (Pixel, nach "rotate"). Der Server sucht die
    Taste bzw. den Schalter an dieser Stelle und sendet den Befehl per MQTT.
    Mit ?token=... nur, wenn im Block "epaper" "touch": true steht. Angemeldet (Bediener/Admin) kann man
    in der Vorschau auf das Bild klicken; dann kommen die Koordinaten als t.x/t.y vom Bild-Button."""
    row, ep, token_ok = _epaper(slug)
    preview = not token_ok
    if preview:
        u = current_user()
        if u is None or not current_app.store.can_view(u, row["id"]):
            abort(403)
        check_csrf()
        if u["role"] not in ("operator", "admin"):
            abort(403)
        who = u["username"]
    else:
        if not ep["touch"]:
            abort(403, 'Schalten per Token ist aus: "touch": true im Block "epaper" setzen.')
        who = "epaper:" + slug
    try:
        if preview and request.form.get("t.x") is not None:
            x, y = int(request.form["t.x"]) // 2, int(request.form["t.y"]) // 2  # Vorschau ist 2-fach groß
        else:
            x = int(float(request.values["x"]))
            y = int(float(request.values["y"]))
    except (KeyError, ValueError):
        abort(400, "x und y fehlen")
    found = epaper.hit(ep, x, y)
    if found is None:
        ok, msg, out = False, "Keine Taste bei %d,%d" % (x, y), {"hit": None}
    else:
        idx, e, box = found
        ok, msg = _send(e, who)
        out = {"hit": idx, "box": box, "label": e["label"] or e["command_topic"]}
    if preview:
        flash(msg, "message" if ok else "error")
        return redirect(url_for("views.dashboard", slug=slug))
    out.update(ok=ok, msg=msg, redraw_ms=ep["redraw_ms"])
    return jsonify(out), (200 if ok or found is None else 503)


@bp.route("/icons/<path:name>")
@login_required
def icon(name):
    # Eigene Symbole: Dateien im Volume unter /data/icons (hochladen unter Verwaltung > Symbole)
    folder = os.path.join(current_app.cfg.DATA_DIR, "icons")
    h = request.args.get("png", type=int)
    if h and name.lower().endswith(".svg"):
        # SVG als PNG in der gewünschten Höhe (Dashboard verlinkt SVG-Symbole so, siehe widgets.py)
        path = safe_join(folder, name)
        if not path or not os.path.isfile(path):
            abort(404)
        try:
            return _png(render.icon_png(path, max(8, min(h, 800))), 86400)
        except Exception as e:
            current_app.logger.warning("Symbol %s lässt sich nicht als PNG darstellen: %s", name, e)
    resp = send_from_directory(folder, name, max_age=86400)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    # SVG-Dateien direkt geöffnet dürfen kein Skript ausführen
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    return resp


# --- Eigenes Konto ---------------------------------------------------------

@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    u = current_user()
    store = current_app.store
    if request.method == "POST":
        check_csrf()
        if request.form.get("new_password"):
            if not store.check_login(u["username"], request.form.get("old_password", "")):
                flash("Aktuelles Passwort ist falsch.", "error")
            elif len(request.form["new_password"]) < 6:
                flash("Das neue Passwort muss mindestens 6 Zeichen haben.", "error")
            else:
                store.set_password(u["id"], request.form["new_password"])
                flash("Passwort geändert.")
        else:
            start = request.form.get("start_dashboard")
            store.update_user(u["id"], theme=request.form.get("theme", "auto"),
                              start_dashboard=int(start) if start else None)
            session.pop("theme", None)
            flash("Einstellungen gespeichert.")
        return redirect(url_for("views.account"))
    return render_template("account.html")

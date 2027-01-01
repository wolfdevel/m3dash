"""E-Paper-Ansicht: ein Dashboard als festes Schwarz-Weiß-Bild (BMP, PNG oder Rohdaten) für ESP32 + Waveshare.

Statt eines Rasters wie im Browser legt man die Elemente pixelgenau fest (wie bei einer FHEM-SVG-Vorlage):
Text, Werte, Uhrzeit, Linien, Rahmen, Symbole, Balken und Verläufe. Gezeichnet wird mit Pillow ohne
Kantenglättung, damit auf dem 1-Bit-Display keine grauen Ränder ausfransen.
"""
import datetime as dt
import io
import os
import re
import time

import matplotlib
from PIL import Image, ImageDraw, ImageFont

ELEMENTS = ("text", "value", "time", "line", "rect", "icon", "image", "bar", "chart", "button", "switch")
TOUCH = ("button", "switch")  # Elemente, die per Touch etwas schalten
FORMATS = ("bmp", "png", "bin")
SERIES_STYLES = ("line", "step", "dotted", "area")
_FONT_DIR = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
FONTS = {  # DejaVu kommt mit matplotlib mit, daher keine zusätzlichen Pakete im Image nötig
    "sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    "mono": ("DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf"),
    "serif": ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf"),
}
_font_cache = {}


# --- Konfiguration prüfen ---------------------------------------------------

def _where(idx):
    return "epaper" if idx < 0 else "E-Paper-Element %d" % (idx + 1)


def _int(e, key, idx, default=None, lo=-10000, hi=10000):
    v = e.get(key, default)
    if v is None:
        raise ValueError("%s (%s): '%s' fehlt" % (_where(idx), e.get("type"), key))
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        raise ValueError("%s: '%s' muss eine Zahl sein" % (_where(idx), key))
    if not lo <= n <= hi:
        raise ValueError("%s: '%s' muss zwischen %d und %d liegen" % (_where(idx), key, lo, hi))
    return n


def _opt_num(e, key, idx):
    if e.get(key) is None:
        return None
    try:
        return float(e[key])
    except (TypeError, ValueError):
        raise ValueError("E-Paper-Element %d: '%s' muss eine Zahl sein" % (idx + 1, key))


def normalize(cfg, command_prefix="m3dash/stat/", publish_allow=None):
    """Prüft den Block "epaper" einer Dashboard-Konfiguration und ergänzt Standardwerte."""
    from . import widgets

    if not isinstance(cfg, dict):
        raise ValueError("'epaper' muss ein JSON-Objekt sein")
    out = {
        "width": _int(cfg, "width", -1, 400, 8, 2000),
        "height": _int(cfg, "height", -1, 300, 8, 2000),
        "rotate": _int(cfg, "rotate", -1, 0, 0, 270),
        "invert": bool(cfg.get("invert", False)),
        "font": str(cfg.get("font", "sans")),
        "token": str(cfg.get("token") or ""),
        "touch": bool(cfg.get("touch", False)),  # Schalten per Token erlauben (Touch-Display)
        "touch_margin": _int(cfg, "touch_margin", -1, 8, 0, 200),
        # nach dem Antippen so lange warten, bis das Gerät das Bild neu holt (Rückmeldung per MQTT abwarten)
        "redraw_ms": _int(cfg, "redraw_ms", -1, 1500, 0, 60000),
        # Topics für Akkustand/Ladezustand des Geräts (&batt, &charging); leer = <Präfix><kurzname>/battery bzw. /charging
        "battery_topic": str(cfg.get("battery_topic") or "").strip(),
        "charging_topic": str(cfg.get("charging_topic") or "").strip(),
        "elements": [],
    }
    for k in ("battery_topic", "charging_topic"):
        if re.search(r"[+#\s]", out[k]) or out[k].startswith("/") or out[k].endswith("/"):
            raise ValueError("epaper: '%s' muss ein Topic ohne +, # und Leerzeichen sein" % k)
        if out[k] and publish_allow is not None and not widgets.publish_allowed(out[k], publish_allow):
            raise ValueError("epaper: Senden auf '%s' ist nicht erlaubt (erlaubt: %s)" % (out[k], ", ".join(publish_allow)))
    if out["rotate"] not in (0, 90, 180, 270):
        raise ValueError("epaper: 'rotate' muss 0, 90, 180 oder 270 sein")
    if out["token"] and not re.match(r"^[A-Za-z0-9_-]{16,128}$", out["token"]):
        raise ValueError("epaper: 'token' braucht mindestens 16 Zeichen aus A–Z, a–z, 0–9, _ und -")
    _check_font(out["font"], -1)
    elements = cfg.get("elements", [])
    if not isinstance(elements, list):
        raise ValueError("epaper: 'elements' muss eine Liste sein")
    for i, e in enumerate(elements):
        if not isinstance(e, dict):
            raise ValueError("E-Paper-Element %d ist kein Objekt" % (i + 1))
        t = e.get("type")
        if t not in ELEMENTS:
            raise ValueError("E-Paper-Element %d: unbekannter Typ '%s' (erlaubt: %s)" % (i + 1, t, ", ".join(ELEMENTS)))
        n = dict(e)
        n["color"] = str(e.get("color", "black"))
        if n["color"] not in ("black", "white"):
            raise ValueError("E-Paper-Element %d: 'color' muss black oder white sein" % (i + 1))
        if t == "line":
            for k in ("x1", "y1", "x2", "y2"):
                n[k] = _int(e, k, i)
            n["width"] = _int(e, "width", i, 1, 1, 50)
        else:
            n["x"] = _int(e, "x", i)
            n["y"] = _int(e, "y", i)
        if t in ("text", "value", "time", "button", "switch"):
            n["font_size"] = _int(e, "font_size", i, 20 if t in TOUCH else 16, 6, 400)
            n["bold"] = bool(e.get("bold", t in TOUCH))
            n["font"] = str(e.get("font", out["font"]))
            _check_font(n["font"], i)
            n["align"] = str(e.get("align", "center" if t in TOUCH else "left"))
            if n["align"] not in ("left", "center", "right"):
                raise ValueError("E-Paper-Element %d: 'align' muss left, center oder right sein" % (i + 1))
        if t == "text":
            n["text"] = str(e.get("text", ""))
        if t == "time":
            n["format"] = str(e.get("format", "%d.%m.%Y %H:%M"))
        if t in ("value", "bar"):
            # gleiche Felder wie beim Widget "value": source, topic bzw. device/reading, json_path, unit, decimals, map
            n["type"] = "value"
            n["kind"] = t
            n["source"] = str(e.get("source") or "mqtt")
            n["key"] = widgets._reading_key(n, i) or str(e.get("topic") or "")
            if not n["key"]:
                raise ValueError("E-Paper-Element %d (%s): 'topic' (MQTT) bzw. 'device' und 'reading' (FHEM) fehlt"
                                 % (i + 1, t))
            n["decimals"] = _int(e, "decimals", i, 1, 0, 6)
            n["unit"] = str(e.get("unit", ""))
            n["stale_after"] = _int(e, "stale_after", i, 0, 0, 10 ** 7)
            n["prefix"] = str(e.get("prefix", ""))
        widgets._scale(n, _where(i))
        if t in TOUCH:
            _touch_element(n, e, i, command_prefix, publish_allow)
        if t in ("rect", "icon", "image", "bar", "chart", "button", "switch"):
            n["w"] = _int(e, "w", i, 0 if t in ("icon", "image") else None, 0, 4000)
            n["h"] = _int(e, "h", i, 0 if t in ("icon", "image") else None, 0, 4000)
        if t == "image":
            _image_element(n, e, i)
        if t == "rect":
            n["fill"] = bool(e.get("fill", False))
            n["width"] = _int(e, "width", i, 1, 1, 50)
        if t == "icon" or (t in TOUCH and e.get("icon")):
            name = str(e.get("icon", ""))
            if not name or "/" in name or "\\" in name or name.startswith("."):
                raise ValueError("E-Paper-Element %d (icon): 'icon' muss ein Dateiname aus Verwaltung > Symbole sein"
                                 % (i + 1))
            n["icon"] = name
            n["size"] = _int(e, "size", i, (n["h"] or 32) if t == "icon" else min(n["h"] // 2, 64), 4, 2000)
            n["threshold"] = _int(e, "threshold", i, 128, 1, 255)
        if t == "bar":
            n["min"] = _opt_num(e, "min", i) if e.get("min") is not None else 0.0
            n["max"] = _opt_num(e, "max", i) if e.get("max") is not None else 100.0
            if n["max"] <= n["min"]:
                raise ValueError("E-Paper-Element %d (bar): 'max' muss größer als 'min' sein" % (i + 1))
            n["vertical"] = bool(e.get("vertical", False))
        if t == "chart":
            n["source"] = str(e.get("source") or "fhem")
            series = e.get("series")
            if isinstance(series, str):
                series = [{"source": series}]
            if not series or not isinstance(series, list):
                raise ValueError("E-Paper-Element %d (chart): 'series' fehlt" % (i + 1))
            for s in series:
                if not isinstance(s, dict) or not s.get("source"):
                    raise ValueError("E-Paper-Element %d (chart): jede Serie braucht 'source'" % (i + 1))
                if s.get("style", "line") not in SERIES_STYLES:
                    raise ValueError("E-Paper-Element %d (chart): 'style' muss einer der Werte %s sein"
                                     % (i + 1, ", ".join(SERIES_STYLES)))
                if s.get("axis", "left") not in ("left", "right"):
                    raise ValueError("E-Paper-Element %d (chart): 'axis' muss left oder right sein" % (i + 1))
            n["series"] = series
            n["hours"] = float(_opt_num(e, "hours", i) or 24)
            for k in ("ymin", "ymax", "y2min", "y2max"):
                n[k] = _opt_num(e, k, i)
            n["frame"] = bool(e.get("frame", False))
            n["minmax"] = bool(e.get("minmax", True))
            n["grid_hours"] = _int(e, "grid_hours", i, 0, 0, 24 * 31)
            n["font_size"] = _int(e, "font_size", i, 12, 6, 100)
            n["font"] = str(e.get("font", "mono"))
            _check_font(n["font"], i)
            n["decimals"] = _int(e, "decimals", i, 1, 0, 6)
            n["smooth"] = _int(e, "smooth", i, 0, 0, 24 * 60)
            for s in series:
                if s.get("smooth") is not None:
                    _int(s, "smooth", i, 0, 0, 24 * 60)
        out["elements"].append(n)
    return out


def _image_element(n, e, i):
    """Bild per URL (z.B. Wetterkarte, Kamera): der Server lädt es, skaliert auf w×h und rastert es auf
    Schwarz-Weiß, Fotos mit Fehlerdiffusion ("dither", Standard), Grafiken besser mit "dither": false."""
    from . import extimg

    url = str(e.get("url") or "").strip()
    if not url:
        raise ValueError("E-Paper-Element %d (image): 'url' fehlt" % (i + 1))
    if not extimg.is_remote(url):
        name = url[len("/icons/"):] if url.startswith("/icons/") else url
        if not name or "/" in name or "\\" in name or name.startswith(".") or ":" in name:
            raise ValueError("E-Paper-Element %d (image): 'url' muss mit http:// oder https:// beginnen oder ein "
                             "Dateiname aus Verwaltung > Symbole sein" % (i + 1))
    if not (n["w"] or n["h"]):
        raise ValueError("E-Paper-Element %d (image): 'w' und/oder 'h' angeben" % (i + 1))
    n["url"] = url
    n["fit"] = str(e.get("fit", "contain"))
    if n["fit"] not in extimg.FITS:
        raise ValueError("E-Paper-Element %d (image): 'fit' muss einer der Werte %s sein"
                         % (i + 1, ", ".join(extimg.FITS)))
    n["dither"] = bool(e.get("dither", True))
    n["threshold"] = _int(e, "threshold", i, 128, 1, 255)
    n["invert"] = bool(e.get("invert", False))
    n["refresh"] = _int(e, "refresh", i, 300, 5, 86400)  # so lange gilt das geladene Bild
    n["verify_tls"] = bool(e.get("verify_tls", True))


def _image(img, e, icon_dir):
    from . import extimg

    src = extimg.load(e["url"], icon_dir, e["refresh"], e["verify_tls"])
    src = extimg.fit(src, e["w"], e["h"], e["fit"])
    gray = extimg.flatten(src).convert("L")
    if e["invert"]:
        gray = gray.point(lambda p: 255 - p)
    if e["dither"]:
        bw = gray.convert("1").convert("L")  # Floyd-Steinberg
    else:
        bw = gray.point(lambda p: 255 if p >= e["threshold"] else 0)
    # nur dort zeichnen, wo das Bild nicht durchsichtig ist (Rand bei "contain", transparente PNGs)
    mask = src.getchannel("A").point(lambda p: 255 if p >= 128 else 0)
    img.paste(bw, (e["x"], e["y"]), mask)


def _touch_element(n, e, i, command_prefix, publish_allow):
    """Taste (button) oder Schalter (switch) zum Antippen: gleiche Felder wie die Widgets, dazu Fläche w/h."""
    from . import widgets

    t = n["type"]
    n["label"] = str(e.get("label", ""))
    try:
        n["command_topic"] = widgets._command_topic(n, i, command_prefix)
    except ValueError:
        raise ValueError("E-Paper-Element %d (%s): 'name' (Subtopic), 'command_topic' oder 'label' fehlt" % (i + 1, t))
    if publish_allow is not None and not widgets.publish_allowed(n["command_topic"], publish_allow):
        raise ValueError("E-Paper-Element %d: Senden auf '%s' ist nicht erlaubt (erlaubt: %s)"
                         % (i + 1, n["command_topic"], ", ".join(publish_allow)))
    n["retain"] = bool(e.get("retain", False))
    n["qos"] = _int(e, "qos", i, 0, 0, 2)
    n["radius"] = _int(e, "radius", i, 8, 0, 200)
    n["width"] = _int(e, "width", i, 2, 0, 50)
    n["source"] = str(e.get("source") or "mqtt")
    n["json_path"] = e.get("json_path")
    if t == "button":
        n.setdefault("payload", "")
        n["key"] = widgets._reading_key(n, i) or str(e.get("topic") or "")
    else:
        n["key"] = widgets._reading_key(n, i) or str(e.get("topic") or n["command_topic"])
        n["on_value"] = str(e.get("on_value", "ON"))
        n["off_value"] = str(e.get("off_value", "OFF"))
        n["payload_on"] = e.get("payload_on", n["on_value"])
        n["payload_off"] = e.get("payload_off", n["off_value"])
        n["text_on"] = str(e.get("text_on", "AN"))
        n["text_off"] = str(e.get("text_off", "AUS"))
        n["show_text"] = bool(e.get("show_text", not n["label"]))


def hit(ep, x, y):
    """Welches Touch-Element liegt am Punkt (x, y)? Koordinaten wie auf dem Display (also nach "rotate").
    Liefert (index, element, kasten in Display-Koordinaten) oder None."""
    W, H = ep["width"], ep["height"]
    r = ep["rotate"]
    # Display-Punkt zurück in Zeichen-Koordinaten (Gegenstück zu img.rotate(-rotate) in render())
    if r == 90:
        x, y = y, H - 1 - x
    elif r == 180:
        x, y = W - 1 - x, H - 1 - y
    elif r == 270:
        x, y = W - 1 - y, x
    best = None
    m = ep["touch_margin"]
    for i, e in enumerate(ep["elements"]):
        if e["type"] not in TOUCH:
            continue
        dx = max(e["x"] - x, 0, x - (e["x"] + e["w"] - 1))
        dy = max(e["y"] - y, 0, y - (e["y"] + e["h"] - 1))
        d = max(dx, dy)
        if d <= m and (best is None or d < best[0]):
            best = (d, i, e)
    if best is None:
        return None
    _, i, e = best
    return i, e, _box_on_display(ep, e)


def _box_on_display(ep, e):
    W, H = ep["width"], ep["height"]
    x1, y1, x2, y2 = e["x"], e["y"], e["x"] + e["w"] - 1, e["y"] + e["h"] - 1
    r = ep["rotate"]
    if r == 90:
        x1, y1, x2, y2 = H - 1 - y2, x1, H - 1 - y1, x2
    elif r == 180:
        x1, y1, x2, y2 = W - 1 - x2, H - 1 - y2, W - 1 - x1, H - 1 - y1
    elif r == 270:
        x1, y1, x2, y2 = y1, W - 1 - x2, y2, W - 1 - x1
    return {"x": x1, "y": y1, "w": x2 - x1 + 1, "h": y2 - y1 + 1}


def _touch(img, draw, e, sources, fill, icon_dir):
    """Taste/Schalter zeichnen: Rahmen mit runden Ecken, Symbol und Beschriftung. Ein eingeschalteter
    Schalter wird gefüllt dargestellt (Schrift in der Gegenfarbe)."""
    from . import widgets

    on = False
    text = e["label"]
    if e["type"] == "switch":
        val, _ = widgets.raw_value(sources, e)
        on = widgets.is_on(e, val)
        state = e["text_on"] if on else (e["text_off"] if val is not None else "?")
        if e["show_text"]:
            text = (text + " " if text else "") + state
    elif e.get("key"):
        s = widgets.state(sources, dict(e, type="value", unit=e.get("unit", ""), decimals=e.get("decimals", 1),
                                        stale_after=0), 0, 0)
        if s:
            text = (text + " " if text else "") + s["t"]
    box = [e["x"], e["y"], e["x"] + e["w"] - 1, e["y"] + e["h"] - 1]
    other = 255 - fill
    if on:
        draw.rounded_rectangle(box, radius=e["radius"], fill=fill)
    elif e["width"]:
        draw.rounded_rectangle(box, radius=e["radius"], outline=fill, width=e["width"])
    fg = other if on else fill
    font = _font(e["font"], e["font_size"], e["bold"], icon_dir)
    cx, cy = e["x"] + e["w"] // 2, e["y"] + e["h"] // 2
    if e.get("icon"):
        size = e["size"]
        ih = size + (4 + e["font_size"] if text else 0)
        top = cy - ih // 2
        # Breite vorab unbekannt (Seitenverhältnis): erst in eine Maske zeichnen, dann mittig einsetzen
        mask = Image.new("L", (e["w"], size), 0)
        if _icon(mask, dict(e, w=0, x=0, y=0), icon_dir, 255):
            bbox = mask.getbbox()
            if bbox:
                part = mask.crop(bbox)
                img.paste(fg, (cx - part.width // 2, top + bbox[1]), part)
        if text:
            draw.text((cx, top + size + 4), text, font=font, fill=fg, anchor="ma")
    elif text:
        draw.text((cx, cy), text, font=font, fill=fg, anchor="mm")


def _check_font(name, i):
    if name in FONTS:
        return
    if not re.match(r"^[A-Za-z0-9_.-]+\.(ttf|otf)$", name):
        raise ValueError("%s: 'font' muss sans, mono, serif oder eine TTF/OTF-Datei aus Verwaltung > Symbole sein"
                         % _where(i))


def check_sources(ep, kinds):
    for i, e in enumerate(ep["elements"]):
        if e["type"] == "value":
            kind = kinds.get(e["source"])
            if kind is None:
                raise ValueError("E-Paper-Element %d: unbekannte Quelle '%s'" % (i + 1, e["source"]))
            if kind == "fhemdb" and ":" not in e["key"]:
                raise ValueError("E-Paper-Element %d: bei FHEM-Quellen 'device' und 'reading' angeben" % (i + 1))
        elif e["type"] == "chart" and kinds.get(e["source"]) != "fhemdb":
            raise ValueError("E-Paper-Element %d (chart): Quelle '%s' ist keine FHEM-Datenbank" % (i + 1, e["source"]))


# --- Zeichnen ---------------------------------------------------------------

def _font(name, size, bold, icon_dir):
    key = (name, size, bold)
    f = _font_cache.get(key)
    if f is None:
        if name in FONTS:
            path = os.path.join(_FONT_DIR, FONTS[name][1 if bold else 0])
        else:
            path = os.path.join(icon_dir, name)  # eigene Schrift, hochgeladen wie ein Symbol
        try:
            f = ImageFont.truetype(path, size)
        except OSError:
            f = ImageFont.truetype(os.path.join(_FONT_DIR, FONTS["sans"][1 if bold else 0]), size)
        if len(_font_cache) > 200:
            _font_cache.clear()
        _font_cache[key] = f
    return f


def _text(draw, e, text, fill, icon_dir):
    font = _font(e["font"], e["font_size"], e["bold"], icon_dir)
    anchor = {"left": "la", "center": "ma", "right": "ra"}[e["align"]]  # y = Oberkante der Schrift
    draw.text((e["x"], e["y"]), text, font=font, fill=fill, anchor=anchor)


def _icon(img, e, icon_dir, fill):
    from . import render

    path = os.path.join(icon_dir, e["icon"])
    if not os.path.isfile(path):
        return False
    if path.lower().endswith(".svg"):
        src = Image.open(io.BytesIO(render.icon_png(path, e["size"])))
    else:
        src = Image.open(path)
        src.load()
    src = src.convert("RGBA")
    w = e["w"] or max(1, int(round(src.width * e["size"] / float(src.height))))
    src = src.resize((w, e["size"]), Image.LANCZOS)
    bg = Image.new("RGBA", src.size, (255, 255, 255, 255))
    gray = Image.alpha_composite(bg, src).convert("L")
    # dunkle Pixel des Symbols werden in der Elementfarbe gesetzt, der Rest bleibt unberührt (transparent)
    mask = gray.point(lambda p: 255 if p < e["threshold"] else 0, "L")
    img.paste(fill, (e["x"], e["y"]), mask)
    return True


def _dotted(draw, pts, fill, width, on=2, off=3):
    """Gepunktete/gestrichelte Linie entlang eines Linienzugs (Pillow kann das nicht selbst)."""
    pos = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx, dy = x2 - x1, y2 - y1
        seg = max(abs(dx), abs(dy))
        for k in range(int(seg) + 1):
            if (pos + k) % (on + off) < on:
                t = k / float(seg) if seg else 0
                x, y = x1 + dx * t, y1 + dy * t
                if width <= 1:
                    draw.point((x, y), fill=fill)
                else:
                    draw.rectangle([x, y, x + width - 1, y + width - 1], fill=fill)
        pos += int(seg)


def _fmt(v, decimals):
    return (("%." + str(decimals) + "f") % v).replace(".", ",")


def smooth(pts, minutes):
    """Gleitender Mittelwert über ein Zeitfenster (Minuten, zentriert): glättet Sensorrauschen und die
    Treppen, die bei 0,1-Grad-Auflösung auf wenigen Pixeln Höhe entstehen."""
    if minutes <= 0 or len(pts) < 3:
        return pts
    half = dt.timedelta(minutes=minutes / 2.0)
    out = []
    lo = hi = 0
    total = 0.0
    for t, _ in pts:
        while hi < len(pts) and pts[hi][0] <= t + half:
            total += pts[hi][1]
            hi += 1
        while pts[lo][0] < t - half:
            total -= pts[lo][1]
            lo += 1
        out.append((t, total / (hi - lo)))
    return out


def _chart(img, draw, e, data, fill, icon_dir):
    x0, y0, w, h = e["x"], e["y"], e["w"], e["h"]
    font = _font(e["font"], e["font_size"], False, icon_dir)
    if e["frame"]:
        draw.rectangle([x0, y0, x0 + w - 1, y0 + h - 1], outline=fill)
    end = dt.datetime.now()
    start = end - dt.timedelta(hours=e["hours"])
    span = (end - start).total_seconds()
    if e["grid_hours"]:
        # senkrechte Punktlinien zu vollen Stunden (z.B. alle 6 h: 0, 6, 12, 18 Uhr; ab 24 h: um Mitternacht)
        g = e["grid_hours"]
        t = start.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
        while t < end:
            if (g < 24 and t.hour % g == 0) or (g >= 24 and t.hour == 0 and t.toordinal() % (g // 24) == 0):
                gx = x0 + int((t - start).total_seconds() / span * (w - 1))
                _dotted(draw, [(gx, y0), (gx, y0 + h - 1)], fill, 1, 1, 3)
            t += dt.timedelta(hours=1)
    pad = e["font_size"] + 4 if e["minmax"] else 1  # Platz für die Min/Max-Beschriftung oben und unten
    data = [(s, smooth(pts, int(s.get("smooth", e["smooth"])))) for s, pts in data]
    if not any(pts for _, pts in data):
        draw.text((x0 + w // 2, y0 + h // 2), "keine Daten", font=font, fill=fill, anchor="mm")
        return
    for axis in ("left", "right"):
        group = [(s, pts) for s, pts in data if pts and s.get("axis", "left") == axis]
        if not group:
            continue
        vals = [p[1] for _, pts in group for p in pts]
        lo = e["ymin" if axis == "left" else "y2min"]
        hi = e["ymax" if axis == "left" else "y2max"]
        lo = min(vals) if lo is None else lo
        hi = max(vals) if hi is None else hi
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        top, bottom = y0 + pad, y0 + h - 1 - pad

        def px(p):
            tx = x0 + (p[0] - start).total_seconds() / span * (w - 1)
            ty = bottom - (p[1] - lo) / (hi - lo) * (bottom - top)
            return (max(x0, min(x0 + w - 1, tx)), max(y0, min(y0 + h - 1, ty)))

        for s, pts in group:
            style = s.get("style", "line")
            lw = int(s.get("width", 1))
            xy = [px(p) for p in pts if p[0] >= start]
            if not xy:
                continue
            if style == "step" or style == "area" and s.get("step"):
                stepped = []
                for a, b in zip(xy, xy[1:]):
                    stepped += [a, (b[0], a[1])]
                xy = stepped + [xy[-1]]
            if style == "area":
                # Fläche als Raster (jeder 2. Punkt), das wirkt auf dem E-Paper wie Grau
                mask = Image.new("1", img.size, 0)
                ImageDraw.Draw(mask).polygon([(xy[0][0], bottom)] + xy + [(xy[-1][0], bottom)], fill=1)
                pattern = Image.new("1", img.size, 0)
                pd = pattern.load()
                for yy in range(int(top), int(bottom) + 1):
                    for xx in range(x0 + (yy % 2), x0 + w, 2):
                        pd[xx, yy] = 1
                img.paste(fill, (0, 0), Image.composite(mask, Image.new("1", img.size, 0), pattern).convert("L"))
            if style == "dotted":
                _dotted(draw, xy, fill, lw)
            elif len(xy) > 1:
                draw.line(xy, fill=fill, width=lw)
            else:
                draw.point(xy[0], fill=fill)
            if e["minmax"] and s.get("minmax", True):
                _minmax(draw, [p for p in pts if p[0] >= start], px, font, fill, e, s, x0, w)


def _minmax(draw, pts, px, font, fill, e, s, x0, w):
    """Kleines Dreieck am Höchst- und Tiefstwert mit Zahl daneben (wie in FHEM-SVG-Plots)."""
    if not pts:
        return
    dec = int(s.get("decimals", e["decimals"]))
    hi = max(pts, key=lambda p: p[1])
    lo = min(pts, key=lambda p: p[1])
    for p, up in ((hi, True), (lo, False)):
        x, y = px(p)
        r = 3
        x = max(x0 + r, min(x0 + w - 1 - r, x))  # Dreieck am Rand nicht abschneiden
        if up:  # Maximum: Dreieck mit Spitze nach unten, Zahl darüber
            draw.polygon([(x - r, y - r - 1), (x + r, y - r - 1), (x, y - 1)], fill=fill)
            ty, anchor = y - r - 2, "md"
        else:
            draw.polygon([(x - r, y + r + 1), (x + r, y + r + 1), (x, y + 1)], fill=fill)
            ty, anchor = y + r + 2, "ma"
        label = _fmt(p[1], dec)
        tw = draw.textlength(label, font=font)
        tx = max(x0 + tw / 2, min(x0 + w - 1 - tw / 2, x))
        draw.text((tx, ty), label, font=font, fill=fill, anchor=anchor)
        if hi is lo:
            break


def render(ep, sources, icon_dir, chart_data=None):
    """Zeichnet das E-Paper-Bild. Liefert ein Pillow-Bild im Modus "1" (schon gedreht)."""
    from . import widgets

    img = Image.new("L", (ep["width"], ep["height"]), 255)
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"  # keine Kantenglättung: auf 1 Bit gibt es kein Grau
    for i, e in enumerate(ep["elements"]):
        fill = 0 if e["color"] == "black" else 255
        t = e["type"]
        try:
            if t == "line":
                draw.line([(e["x1"], e["y1"]), (e["x2"], e["y2"])], fill=fill, width=e["width"])
            elif t == "rect":
                box = [e["x"], e["y"], e["x"] + e["w"] - 1, e["y"] + e["h"] - 1]
                if e["fill"]:
                    draw.rectangle(box, fill=fill)
                else:
                    draw.rectangle(box, outline=fill, width=e["width"])
            elif t == "text":
                _text(draw, e, e["text"], fill, icon_dir)
            elif t == "time":
                _text(draw, e, widgets.strftime_de(e["format"]), fill, icon_dir)
            elif t == "value" and e["kind"] == "value":
                s = widgets.state(sources, e, i, 0)
                _text(draw, e, e["prefix"] + s["t"], fill, icon_dir)
            elif t == "value":  # Balken
                val, _ = widgets.raw_value(sources, e)
                draw.rectangle([e["x"], e["y"], e["x"] + e["w"] - 1, e["y"] + e["h"] - 1], outline=fill)
                try:
                    num = float(str(val).replace(",", "."))
                except ValueError:
                    num = None
                if num is not None:
                    frac = max(0.0, min(1.0, (num - e["min"]) / (e["max"] - e["min"])))
                    if e["vertical"]:
                        fh = int(round((e["h"] - 4) * frac))
                        if fh:
                            draw.rectangle([e["x"] + 2, e["y"] + e["h"] - 2 - fh, e["x"] + e["w"] - 3,
                                            e["y"] + e["h"] - 3], fill=fill)
                    else:
                        fw = int(round((e["w"] - 4) * frac))
                        if fw:
                            draw.rectangle([e["x"] + 2, e["y"] + 2, e["x"] + 1 + fw, e["y"] + e["h"] - 3], fill=fill)
            elif t == "icon":
                _icon(img, e, icon_dir, fill)
            elif t == "image":
                _image(img, e, icon_dir)
            elif t in TOUCH:
                _touch(img, draw, e, sources, fill, icon_dir)
            elif t == "chart":
                _chart(img, draw, e, (chart_data or {}).get(i, []), fill, icon_dir)
        except Exception as ex:  # ein kaputtes Element soll nicht das ganze Bild verhindern
            import logging
            logging.getLogger(__name__).warning("E-Paper-Element %d (%s): %s", i + 1, t, ex)
    if ep["rotate"]:
        img = img.rotate(-ep["rotate"], expand=True)  # im Uhrzeigersinn, wie das Display eingebaut ist
    out = img.point(lambda p: 255 if p >= 128 else 0).convert("1", dither=Image.Dither.NONE)
    if ep["invert"]:
        out = out.point(lambda p: 255 - p)
    return out


def encode(img, fmt):
    """bmp: 1 Bit/Pixel mit Palette (schwarz, weiß), wie es BMP-Lader auf dem ESP32 (z.B. GxEPD2) erwarten.
    bin: Rohdaten, Zeile für Zeile von oben, 8 Pixel je Byte, höchstes Bit links, 1 = weiß, Zeilen auf
    ganze Bytes aufgefüllt. Das ist das Pufferformat der Waveshare-Treiber und lässt sich direkt schicken.
    png: 8-Bit-Graustufen (nur Schwarz und Weiß), weil der Kindle (eips -g) 1-Bit-PNGs nicht zuverlässig
    anzeigt; dient auch als Vorschau im Browser."""
    if fmt == "bin":
        return img.tobytes("raw", "1")
    buf = io.BytesIO()
    if fmt == "png":
        img.convert("L").save(buf, format="PNG", optimize=True)
    else:
        img.save(buf, format="BMP")
    return buf.getvalue()

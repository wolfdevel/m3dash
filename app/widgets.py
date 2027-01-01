"""Dashboard-Konfiguration prüfen und Widget-Zustände aus MQTT-Werten berechnen.

Das Ergebnis ist bewusst "dumm" für den Browser: fertiger Text, CSS-Klasse, Balkenbreite oder
Bild-URL. So reicht im Browser ES3-JavaScript (Kindle 4, iPad 2) oder sogar gar keines.
"""
import json
import math
import re
import time

from paho.mqtt.client import topic_matches_sub

CHART_STYLES = ("line", "step", "area", "bar", "points")
TYPES = ("heading", "value", "text", "gauge", "bar", "switch", "button", "chart", "image")
IMAGE_FITS = ("contain", "cover", "fill")
SCALABLE = ("value", "gauge", "bar")  # Typen, deren Zahl "scale" umrechnet
SIZES = ("xs", "s", "m", "l", "xl")
# Standard-Symbolgröße (px) je Größenstufe
ICON_SIZES = {"xs": 24, "s": 36, "m": 48, "l": 64, "xl": 80}
# Skalierung der Gauge-Bilder je Größenstufe
GAUGE_SCALE = {"xs": 0.5, "s": 0.7, "m": 1.0, "l": 1.3, "xl": 1.6}
LEGEND = ("compact", "title", "top", "bottom", "inside", "none")

DEFAULTS = {
    "width": 1,
    "decimals": 1,
    "unit": "",
    "stale_after": 0,  # Sekunden; 0 = nie als veraltet markieren
}


# Zeitanzeige in der Kopfzeile ("Stand ..."), je Dashboard änderbar über den Block "clock"
CLOCK_DEFAULTS = {"format": "%H:%M:%S", "prefix": "Stand ", "size": None, "font": "", "bold": False}
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
           "November", "Dezember")
# Schriftnamen für CSS: nur Buchstaben, Ziffern, Leerzeichen, Komma, Bindestrich und Anführungszeichen
_FONT_RE = re.compile(r"^[A-Za-z0-9 ,'\"_-]{0,120}$")


def strftime_de(fmt, t=None):
    """time.strftime mit deutschen Tages- und Monatsnamen (%A %a %B %b), unabhängig vom Locale des Containers."""
    t = time.localtime() if t is None else t
    fmt = (fmt.replace("%%", "\0").replace("%A", _DAYS[t.tm_wday]).replace("%a", _DAYS[t.tm_wday][:2])
           .replace("%B", _MONTHS[t.tm_mon - 1]).replace("%b", _MONTHS[t.tm_mon - 1][:3]).replace("\0", "%%"))
    return time.strftime(fmt, t)


def clock_text(cfg):
    """Text der Zeitanzeige in der Kopfzeile, z.B. "Stand 14:05:09"."""
    c = cfg.get("clock") or CLOCK_DEFAULTS
    return c["prefix"] + strftime_de(c["format"])


def _clock(c):
    """Prüft den Block "clock" (Zeitanzeige in der Kopfzeile)."""
    if c is None:
        return dict(CLOCK_DEFAULTS)
    if isinstance(c, str):  # Kurzform: nur das Format
        c = {"format": c}
    if not isinstance(c, dict):
        raise ValueError("'clock' muss ein Objekt oder ein Format-Text sein")
    n = dict(CLOCK_DEFAULTS)
    n.update(c)
    n["format"] = str(n["format"])
    n["prefix"] = str(n["prefix"] if n["prefix"] is not None else "")
    try:
        strftime_de(n["format"])
    except ValueError as ex:
        raise ValueError("'clock': ungültiges 'format' (%s)" % ex)
    if n["size"] not in (None, "", "title"):
        try:
            n["size"] = int(n["size"])
        except (TypeError, ValueError):
            raise ValueError("'clock': 'size' muss eine Zahl (Pixel) oder \"title\" sein")
        if not 6 <= n["size"] <= 200:
            raise ValueError("'clock': 'size' muss zwischen 6 und 200 liegen")
    n["font"] = str(n["font"] or "")
    if not _FONT_RE.match(n["font"]):
        raise ValueError("'clock': 'font' darf nur Schriftnamen enthalten (Buchstaben, Ziffern, Komma, Anführungszeichen)")
    n["bold"] = bool(n["bold"])
    # fertiges CSS für die Kopfzeile; "title" = gleiche Schrift wie der Dashboard-Name
    css = ""
    if n["size"] == "title":
        css += "font-size:20px;font-weight:bold;margin-left:0;padding:6px 8px 6px 2px;"
    elif n["size"]:
        css += "font-size:%dpx;" % n["size"]
    if n["bold"]:
        css += "font-weight:bold;"
    if n["font"]:
        css += "font-family:%s;" % n["font"]
    n["css"] = css
    return n


def _num(v, name, wi):
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError("Widget %d: '%s' muss eine Zahl sein" % (wi + 1, name))


def _scale(n, where):
    """Umrechnungsfaktor "scale" prüfen, z.B. 0.001 für W -> kW oder -1 zum Umdrehen des Vorzeichens."""
    if n.get("scale") is None:
        return
    try:
        n["scale"] = float(n["scale"])
    except (TypeError, ValueError):
        raise ValueError("%s: 'scale' muss eine Zahl sein" % where)
    if not math.isfinite(n["scale"]) or n["scale"] == 0:
        raise ValueError("%s: 'scale' darf nicht 0 sein" % where)


def publish_allowed(topic, allow):
    return any(topic_matches_sub(pattern, topic) for pattern in allow)


_UMLAUTE = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}


def subtopic_name(text):
    """Aus einer Beschriftung einen Topic-Namen machen: "Stehlampe Küche" -> "stehlampe_kueche"."""
    s = "".join(_UMLAUTE.get(c, c) for c in str(text).lower())
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def _command_topic(n, i, prefix):
    """Sende-Topic eines Schalters/Buttons: Präfix + eigenes Subtopic ("name", sonst aus "label")."""
    if n.get("command_topic"):
        return n["command_topic"]
    name = str(n.get("name") or subtopic_name(n.get("label", "")))
    if not name:
        raise ValueError("Widget %d (%s): 'name' (Subtopic) oder 'label' fehlt" % (i + 1, n["type"]))
    if not re.match(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$", name):
        raise ValueError("Widget %d: 'name' darf nur Buchstaben, Ziffern, _ - und / enthalten" % (i + 1))
    return prefix + name


def _icon_url(v, base, wi):
    """Symbol: volle URL (http/https), absoluter Pfad oder Dateiname unter "icon_base" (Standard /icons/)."""
    if not v:
        return ""
    v = str(v).strip()
    if re.match(r"^https?://", v, re.I) or v.startswith("/"):
        return v
    if ":" in v or ".." in v:
        raise ValueError("Widget %d: ungültiges Symbol '%s'" % (wi + 1, v))
    return base + v


def _int(v, name, wi, lo, hi):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        raise ValueError("Widget %d: '%s' muss eine Zahl sein" % (wi + 1, name))
    if not lo <= n <= hi:
        raise ValueError("Widget %d: '%s' muss zwischen %d und %d liegen" % (wi + 1, name, lo, hi))
    return n


def normalize(config, publish_allow=None, command_prefix="m3dash/stat/"):
    """Prüft eine Dashboard-Konfiguration (dict) und ergänzt Standardwerte."""
    if not isinstance(config, dict):
        raise ValueError("Die Konfiguration muss ein JSON-Objekt sein")
    out = {
        "columns": int(config.get("columns", 3)),
        "refresh": max(2, int(config.get("refresh", 10))),
        "chart_refresh": max(30, int(config.get("chart_refresh", 300))),
        "size": str(config.get("size", "m")),
        "frame": bool(config.get("frame", True)),
        "mobile_stack": bool(config.get("mobile_stack", True)),
        "icon_base": str(config.get("icon_base", "/icons/")),
        "clock": _clock(config.get("clock")),
        "eink_flash": int(config.get("eink_flash", 15)),
        "widgets": [],
    }
    if not 1 <= out["columns"] <= 12:
        raise ValueError("'columns' muss zwischen 1 und 12 liegen")
    if not 0 <= out["eink_flash"] <= 1440:
        raise ValueError("'eink_flash' muss zwischen 0 (aus) und 1440 Minuten liegen")
    if out["size"] not in SIZES:
        raise ValueError("'size' muss einer der Werte %s sein" % ", ".join(SIZES))
    if out["icon_base"] and not out["icon_base"].endswith("/"):
        out["icon_base"] += "/"
    widgets = config.get("widgets", [])
    if not isinstance(widgets, list):
        raise ValueError("'widgets' muss eine Liste sein")
    for i, w in enumerate(widgets):
        if not isinstance(w, dict):
            raise ValueError("Widget %d ist kein Objekt" % (i + 1))
        t = w.get("type")
        if t not in TYPES:
            raise ValueError("Widget %d: unbekannter Typ '%s' (erlaubt: %s)" % (i + 1, t, ", ".join(TYPES)))
        n = dict(DEFAULTS)
        n.update(w)
        n["width"] = max(1, min(out["columns"], int(n["width"])))
        n["label"] = str(n.get("label", ""))
        n["size"] = str(n.get("size", out["size"]))
        if n["size"] not in SIZES:
            raise ValueError("Widget %d: 'size' muss einer der Werte %s sein" % (i + 1, ", ".join(SIZES)))
        n["frame"] = bool(n.get("frame", out["frame"]))
        if n.get("font_size") is not None:
            n["font_size"] = _int(n["font_size"], "font_size", i, 6, 200)
        if t != "chart" and n.get("height") is not None:
            n["height"] = _int(n["height"], "height", i, 0, 2000)
        n["align"] = str(n.get("align", ""))
        if n["align"] not in ("", "left", "center", "right"):
            raise ValueError("Widget %d: 'align' muss left, center oder right sein" % (i + 1))
        for k in ("icon", "icon_on", "icon_off"):
            n[k] = _icon_url(n.get(k), out["icon_base"], i)
        if t == "switch" and (n["icon"] or n["icon_on"] or n["icon_off"]):
            n["icon"] = n["icon"] or n["icon_off"] or n["icon_on"]
            n["icon_on"] = n["icon_on"] or n["icon"]
            n["icon_off"] = n["icon_off"] or n["icon"]
        n["icon_size"] = _int(n.get("icon_size", ICON_SIZES[n["size"]]), "icon_size", i, 8, 400)
        for k in ("icon", "icon_on", "icon_off"):
            n[k] = _svg_as_png(n[k], n["icon_size"])
        n["half"] = bool(n.get("half", False))
        if n["half"] and t not in ("button", "switch"):
            raise ValueError("Widget %d: 'half' gibt es nur für Buttons und Schalter" % (i + 1))
        # Woher der Wert kommt: "source" wählt die Quelle (Standard "mqtt", Diagramme "fhem"),
        # bei FHEM-Quellen gibt "device" + "reading" (oder "reading": "GERÄT:READING") den Wert an.
        n["source"] = str(n.get("source") or ("fhem" if t == "chart" else "mqtt"))
        if t != "chart":
            n["key"] = _reading_key(n, i) or n.get("topic") or ""
        if t in ("value", "text", "gauge", "bar") and not n["key"]:
            raise ValueError("Widget %d (%s): 'topic' (MQTT) bzw. 'device' und 'reading' (FHEM) fehlt" % (i + 1, t))
        _scale(n, "Widget %d" % (i + 1))
        if t in ("gauge", "bar"):
            n["min"] = _num(n.get("min", 0), "min", i)
            n["max"] = _num(n.get("max", 100), "max", i)
            if n["max"] <= n["min"]:
                raise ValueError("Widget %d: 'max' muss größer als 'min' sein" % (i + 1))
        if t in ("switch", "button"):
            n["command_topic"] = _command_topic(n, i, command_prefix)
        if t == "switch":
            n.setdefault("topic", n["command_topic"])
            n["key"] = n["key"] or n["topic"]
            n.setdefault("on_value", "ON")
            n.setdefault("off_value", "OFF")
            n.setdefault("payload_on", n["on_value"])
            n.setdefault("payload_off", n["off_value"])
            n.setdefault("text_on", "AN")
            n.setdefault("text_off", "AUS")
            n["show_text"] = bool(n.get("show_text", not (n["icon"] or n["icon_on"] or n["icon_off"])))
        if t == "button":
            n.setdefault("payload", "")
            n.setdefault("text", "" if n["icon"] else (n["label"] or "Ausführen"))
        if t in ("switch", "button"):
            if publish_allow is not None and not publish_allowed(n["command_topic"], publish_allow):
                raise ValueError("Widget %d: Senden auf '%s' ist nicht erlaubt (erlaubt: %s)"
                                 % (i + 1, n["command_topic"], ", ".join(publish_allow)))
            n["retain"] = bool(n.get("retain", False))
            n["qos"] = int(n.get("qos", 0))
            n["confirm"] = bool(n.get("confirm", False))
        if t == "image":
            _image(n, i, out["icon_base"])
        if t == "chart":
            series = n.get("series")
            if isinstance(series, str):
                series = [{"source": series}]
            if not series or not isinstance(series, list):
                raise ValueError("Widget %d (chart): 'series' fehlt" % (i + 1))
            for s in series:
                if not isinstance(s, dict) or not s.get("source"):
                    raise ValueError("Widget %d (chart): jede Serie braucht 'source'" % (i + 1))
                if s.get("style", "line") not in CHART_STYLES:
                    raise ValueError("Widget %d (chart): unbekannter 'style' '%s' (erlaubt: %s)"
                                     % (i + 1, s.get("style"), ", ".join(CHART_STYLES)))
                if s.get("axis", "left") not in ("left", "right"):
                    raise ValueError("Widget %d (chart): 'axis' muss 'left' oder 'right' sein" % (i + 1))
            n["series"] = series
            n["hours"] = _num(n.get("hours", 24), "hours", i)
            n["height"] = _int(n.get("height", 220), "height", i, 80, 1200)
            if n.get("legend", "compact") not in LEGEND:
                raise ValueError("Widget %d (chart): 'legend' muss einer der Werte %s sein" % (i + 1, ", ".join(LEGEND)))
        out["widgets"].append(n)
    _pair_halves(out["widgets"])
    if config.get("epaper") is not None:
        from . import epaper  # E-Paper-Bild (BMP für ESP32), siehe epaper.py
        out["epaper"] = epaper.normalize(config["epaper"], command_prefix, publish_allow)
    return out


def _image(n, i, icon_base):
    """Widget "image": Bild per URL mit vorgegebener Breite/Höhe. Mit "proxy": true lädt und skaliert der
    Server das Bild (für Kindle/alte Browser, interne Kameras, Zugangsdaten in der URL)."""
    url = str(n.get("url") or "").strip()
    if not url:
        raise ValueError("Widget %d (image): 'url' fehlt" % (i + 1))
    if not re.match(r"^https?://", url, re.I):
        if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
            raise ValueError("Widget %d (image): 'url' muss mit http:// oder https:// beginnen" % (i + 1))
        url = _icon_url(url, icon_base, i)  # eigenes Bild aus Verwaltung > Symbole
        if not url.startswith("/"):
            raise ValueError("Widget %d (image): 'url' muss mit http:// oder https:// beginnen" % (i + 1))
    n["url"] = url
    n["img_width"] = _int(n.get("img_width", 0), "img_width", i, 0, 4000)
    n["img_height"] = _int(n.get("img_height", 0), "img_height", i, 0, 4000)
    n["fit"] = str(n.get("fit", "contain"))
    if n["fit"] not in IMAGE_FITS:
        raise ValueError("Widget %d (image): 'fit' muss einer der Werte %s sein" % (i + 1, ", ".join(IMAGE_FITS)))
    n["refresh"] = _int(n.get("refresh", 0), "refresh", i, 0, 86400)
    if 0 < n["refresh"] < 5:
        n["refresh"] = 5
    has_login = bool(re.match(r"^https?://[^/@]+@", url, re.I))
    # Zugangsdaten in der URL nie an den Browser geben: dann lädt immer der Server
    n["proxy"] = bool(n.get("proxy", False)) or has_login
    if n["proxy"] and url.startswith("/") and not url.startswith("/icons/"):
        raise ValueError("Widget %d (image): mit 'proxy' nur http(s)-Adressen oder Bilder aus /icons/" % (i + 1))
    n["verify_tls"] = bool(n.get("verify_tls", True))


def image_src(w, dash_id, idx, theme):
    """Adresse für das <img> eines Bild-Widgets (ohne Zeitstempel zum Neuladen)."""
    if w["proxy"]:
        return "/img/ext/%d/%d?th=%s" % (dash_id, idx, theme)
    return w["url"]


def _pair_halves(ws):
    """Zwei aufeinanderfolgende Widgets mit "half": true und gleicher Breite teilen sich eine Zelle
    (oben/unten), z.B. Rollo auf/ab. "pair" ist dann "top" bzw. "bottom"."""
    i = 0
    while i < len(ws):
        ws[i]["pair"] = ""
        if ws[i]["half"] and i + 1 < len(ws) and ws[i + 1]["half"] and ws[i + 1]["width"] == ws[i]["width"]:
            ws[i]["pair"], ws[i + 1]["pair"] = "top", "bottom"
            i += 2
        else:
            i += 1


def _svg_as_png(url, size):
    """Eigene SVG-Symbole (unter /icons/) als PNG in Symbolgröße ausliefern lassen: Android 2.x kann kein SVG,
    der Kindle verzerrt SVGs ohne Größenangabe. Fremde URLs bleiben unverändert."""
    if url.startswith("/icons/") and url.lower().endswith(".svg"):
        return "%s?png=%d" % (url, size)
    return url


# Zeichenketten zuerst, damit z.B. "http://..." oder "#d9822b" nicht als Kommentar gilt
_JSONC_RE = re.compile(r'"(?:\\.|[^"\\\n])*"?|//[^\n]*|#[^\n]*|/\*.*?\*/|/\*', re.S)
_TRAILING_COMMA_RE = re.compile(r'"(?:\\.|[^"\\\n])*"?|(?<![\[{,\s])(\s*),(?=\s*[\]}])')


def loads(text):
    """JSON mit Kommentaren (//, # und /* */) und überzähligem Komma vor ] oder } lesen.

    Kommentare werden durch Leerzeichen ersetzt, damit Zeile und Spalte in Fehlermeldungen stimmen.
    """
    def blank(m):
        s = m.group(0)
        if s.startswith('"'):
            return s
        if s == "/*":
            raise json.JSONDecodeError("Kommentar /* ohne */", text, m.start())
        return re.sub(r"[^\n]", " ", s)

    clean = _JSONC_RE.sub(blank, text)
    clean = _TRAILING_COMMA_RE.sub(lambda m: m.group(0) if m.group(1) is None else m.group(1) + " ", clean)
    return json.loads(clean)


def reindent(text, step=2):
    """Gültiges JSON (mit Kommentaren) zeilenweise einrücken.

    Geändert wird nur der Leerraum am Zeilenanfang, Zeilenumbrüche und Kommentare bleiben. Mehrzeilige
    Kommentare werden als Block verschoben, ihre innere Einrückung bleibt.
    """
    comment_start = {}  # Zeile, die in einem /* */ beginnt -> Zeile, in der der Kommentar anfängt

    def mask(m):
        if m.group(0).startswith("/*"):
            first = text.count("\n", 0, m.start())
            for n in range(1, m.group(0).count("\n") + 1):
                comment_start[first + n] = first
        return re.sub(r"[^\n]", " ", m.group(0))

    masked = _JSONC_RE.sub(mask, text).split("\n")  # nur noch Klammern, Kommas, Zahlen
    out, shift, stack = [], [], []  # stack: Einrückung der Zeile, in der die Klammer geöffnet wurde
    for i, line in enumerate(text.split("\n")):
        body = line.lstrip(" \t")
        old = len(line[:len(line) - len(body)].expandtabs(step))
        if i in comment_start:
            indent = max(0, old + shift[comment_start[i]])
        else:
            indent = stack[-1] + step if stack else 0
            closing = re.match(r"[\]}\s]*", masked[i]).group(0)
            closing = closing.count("]") + closing.count("}")
            if closing and closing <= len(stack):
                indent = stack[-closing]
        for ch in masked[i]:
            if ch in "[{":
                stack.append(indent)
            elif ch in "]}" and stack:
                stack.pop()
        shift.append(indent - old)
        out.append(" " * indent + body if body else "")
    return "\n".join(out)


def parse(text, command_prefix="m3dash/stat/"):
    try:
        data = loads(text)
    except ValueError as e:
        raise ValueError("Kein gültiges JSON: %s" % e)
    return normalize(data, command_prefix=command_prefix)


def _reading_key(n, i):
    """FHEM-Reading eines Widgets als "GERÄT:READING" oder "" ohne device/reading."""
    device, reading = str(n.get("device") or ""), str(n.get("reading") or "")
    if reading and not device and ":" in reading:
        device, reading = reading.split(":", 1)
    if not device and not reading:
        return ""
    if not (device and reading):
        raise ValueError("Widget %d: 'device' und 'reading' gehören zusammen" % (i + 1))
    return device + ":" + reading


def check_sources(config, kinds):
    """Prüft beim Speichern, ob alle Widgets vorhandene und passende Quellen verwenden.

    kinds: {Quellenname: "mqtt" | "fhemdb"}
    """
    if config.get("epaper"):
        from . import epaper
        epaper.check_sources(config["epaper"], kinds)
    for i, w in enumerate(config["widgets"]):
        if w["type"] in ("heading", "image") or (w["type"] == "button" and not w.get("key")):
            continue
        name = w["source"]
        if name not in kinds:
            raise ValueError("Widget %d: unbekannte Quelle '%s' (vorhanden: %s)"
                             % (i + 1, name, ", ".join(sorted(kinds)) or "keine"))
        kind = kinds[name]
        if w["type"] == "chart":
            if kind != "fhemdb":
                raise ValueError("Widget %d (chart): Quelle '%s' ist keine FHEM-Datenbank" % (i + 1, name))
        elif kind == "mqtt" and (w.get("device") or w.get("reading")):
            raise ValueError("Widget %d: 'device'/'reading' gibt es nur bei FHEM-Quellen, "
                             "für MQTT 'topic' angeben" % (i + 1))
        elif kind == "fhemdb" and ":" not in w["key"]:
            raise ValueError("Widget %d: Quelle '%s' ist eine FHEM-Datenbank, dafür 'device' und 'reading' "
                             "angeben" % (i + 1, name))


def _extract(raw, path):
    """Wert aus JSON-Payload holen, z.B. path='temperature' oder 'state.brightness' oder 'list.0'."""
    if not path:
        return raw
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    for part in str(path).split("."):
        if isinstance(data, dict):
            data = data.get(part)
        elif isinstance(data, list):
            try:
                data = data[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if data is None:
            return None
    if isinstance(data, bool):
        return "true" if data else "false"
    if isinstance(data, (dict, list)):
        return json.dumps(data, ensure_ascii=False)
    return str(data)


def _fmt_num(v, decimals):
    s = ("%." + str(int(decimals)) + "f") % v
    if s.startswith("-") and not s.strip("-0."):  # kein "-0,0" bei kleinen negativen Werten
        s = s[1:]
    return s.replace(".", ",")  # deutsche Schreibweise


def raw_value(sources, w):
    """(Wert als String oder None, Alter in Sekunden oder None)."""
    src = sources.get(w["source"])
    entry = src.get(w["key"]) if src is not None and w.get("key") else None
    if entry is None:
        return None, None
    payload, ts = entry
    val = _extract(payload, w.get("json_path"))
    if w.get("scale") is not None and w["type"] in SCALABLE and val is not None and val not in (w.get("map") or {}):
        try:
            val = repr(float(val.replace(",", ".")) * w["scale"])
        except ValueError:
            pass  # kein Zahlenwert (z.B. "unavailable"): unverändert anzeigen
    return val, time.time() - ts


def state(sources, w, idx, dash_id, theme="light"):
    """Zustand eines Widgets für Anzeige/Polling: dict mit t (Text), c (CSS-Klasse), p (Prozent), i (Bild)."""
    t = w["type"]
    if t in ("heading", "chart", "image"):
        return None
    if t == "button" and not w.get("key"):
        return None
    val, age = raw_value(sources, w)
    stale = val is None or (w["stale_after"] and age is not None and age > w["stale_after"])
    cls = "stale" if stale else ""
    mapping = w.get("map") or {}
    if val is None:
        return {"t": "–", "c": "stale", "p": 0, "i": w.get("icon_off", "") if t == "switch" else ""}

    if t == "switch":
        on = is_on(w, val)
        off = val.strip().lower() == str(w["off_value"]).lower()
        text = w["text_on"] if on else (w["text_off"] if off else mapping.get(val, val))
        icon = (w["icon_on"] if on else w["icon_off"]) if w.get("icon_on") or w.get("icon_off") else ""
        return {"t": text, "c": ("on" if on else "off") + (" stale" if stale else ""), "p": 0, "i": icon}

    if val in mapping:
        return {"t": str(mapping[val]), "c": cls, "p": 0, "i": ""}

    num = None
    try:
        num = float(val.replace(",", "."))
    except (ValueError, AttributeError):
        pass

    if t in ("value", "button") or (t in ("gauge", "bar") and num is None):
        if num is not None and t != "button":
            text = _fmt_num(num, w["decimals"])
        else:
            text = val
        if w["unit"]:
            text = text + " " + w["unit"]
        return {"t": text, "c": cls + _level(w, num), "p": 0, "i": ""}

    if t == "text":
        return {"t": val, "c": cls, "p": 0, "i": ""}

    text = _fmt_num(num, w["decimals"]) + ((" " + w["unit"]) if w["unit"] else "")
    pct = (num - w["min"]) / (w["max"] - w["min"]) * 100.0
    pct = max(0.0, min(100.0, pct))
    if t == "bar":
        return {"t": text, "c": cls + _level(w, num), "p": round(pct, 1), "i": ""}
    # gauge: Bild-URL mit gerundetem Wert, damit der Browser-Cache greift
    q = round(num, int(w["decimals"]))
    return {"t": text, "c": cls + _level(w, num), "p": round(pct, 1),
            "i": "/img/gauge/%d/%d.png?th=%s&sz=%s&v=%s" % (dash_id, idx, theme, w["size"], q)}


def is_on(w, val):
    """Schalter an? Groß-/Kleinschreibung egal: FHEM meldet "on", Zigbee2MQTT "ON"."""
    return val is not None and val.strip().lower() == str(w["on_value"]).lower()


def _level(w, num):
    """Optionale Schwellwerte: "warn_above", "warn_below" -> CSS-Klasse 'warn'."""
    if num is None:
        return ""
    if "warn_above" in w and num > float(w["warn_above"]):
        return " warn"
    if "warn_below" in w and num < float(w["warn_below"]):
        return " warn"
    return ""


EXAMPLE = {
    "columns": 3,
    "refresh": 10,
    "chart_refresh": 300,
    "widgets": [
        {"type": "heading", "label": "Wohnzimmer", "width": 3},
        {"type": "value", "label": "Temperatur", "topic": "zigbee2mqtt/wohnzimmer_sensor",
         "json_path": "temperature", "unit": "°C", "decimals": 1, "stale_after": 3600},
        {"type": "gauge", "label": "Luftfeuchte", "topic": "zigbee2mqtt/wohnzimmer_sensor",
         "json_path": "humidity", "unit": "%", "decimals": 0, "min": 0, "max": 100, "warn_above": 65},
        {"type": "bar", "label": "Batterie", "topic": "zigbee2mqtt/wohnzimmer_sensor",
         "json_path": "battery", "unit": "%", "decimals": 0, "min": 0, "max": 100, "warn_below": 20},
        {"type": "switch", "label": "Stehlampe", "topic": "zigbee2mqtt/stehlampe", "json_path": "state",
         "name": "stehlampe", "payload_on": "{\"state\":\"ON\"}",
         "payload_off": "{\"state\":\"OFF\"}"},
        {"type": "button", "label": "Garagentor", "text": "Öffnen/Schließen",
         "name": "garagentor", "payload": "TOGGLE", "confirm": True},
        {"type": "text", "label": "Status Waschmaschine", "topic": "haushalt/waschmaschine/status",
         "map": {"0": "Aus", "1": "Läuft", "2": "Fertig"}},
        {"type": "chart", "label": "Temperatur letzte 24 h", "width": 3, "hours": 24,
         "series": [{"source": "Wohnzimmer_Sensor:temperature", "label": "Wohnzimmer"}]},
    ],
}

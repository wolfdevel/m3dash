"""Externe Bilder (Bild-URL) serverseitig laden und auf eine feste Größe bringen.

Gebraucht vom Widget "image" mit "proxy": true und vom E-Paper-Element "image". Der Server holt das Bild selbst,
damit es auch auf Geräten erscheint, die die Quelle nicht erreichen oder nicht anzeigen können (Kindle 4 ohne
aktuelles TLS, Zugangsdaten in der URL, internes Netz), und skaliert es passend, für E-Ink in Graustufen.
"""
import base64
import io
import os
import re
import ssl
import threading
import time
import urllib.parse
import urllib.request

from PIL import Image, ImageOps

FITS = ("contain", "cover", "fill")
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 40 * 1000 * 1000
TIMEOUT = 10

_lock = threading.Lock()
_cache = {}  # (url, verify) -> (Zeitpunkt, bytes oder Exception)
_CACHE_MAX = 60


def is_remote(url):
    return bool(re.match(r"^https?://", url or "", re.I))


def fetch(url, ttl=60, verify=True):
    """Rohdaten eines Bildes über http(s). Benutzer und Passwort in der URL (http://user:pass@kamera/...)
    werden als Basic-Auth gesendet. Ergebnis (auch Fehler) wird ttl Sekunden zwischengespeichert, damit ein
    Dashboard mit mehreren Geräten die Quelle nicht bei jedem Abruf belastet."""
    key = (url, verify)
    now = time.time()
    with _lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < max(5, ttl):
        if isinstance(hit[1], Exception):
            raise hit[1]
        return hit[1]
    try:
        data = _download(url, verify)
    except Exception as e:  # Fehler kurz merken: eine tote Kamera soll nicht jeden Abruf 10 s aufhalten
        data = RuntimeError("Bild %s nicht ladbar: %s" % (_hide_password(url), e))
        now = time.time() - max(5, ttl) + 30
    with _lock:
        if len(_cache) > _CACHE_MAX:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[: _CACHE_MAX // 2]:
                _cache.pop(k, None)
        _cache[key] = (now, data)
    if isinstance(data, Exception):
        raise data
    return data


def _hide_password(url):
    return re.sub(r"//[^/@]*:[^/@]*@", "//***@", url)


def _download(url, verify):
    if not is_remote(url):
        raise ValueError("nur http:// und https:// werden geladen")
    parts = urllib.parse.urlsplit(url)
    headers = {"User-Agent": "m3dash/1.0", "Accept": "image/*"}
    if parts.username is not None:
        cred = "%s:%s" % (urllib.parse.unquote(parts.username), urllib.parse.unquote(parts.password or ""))
        headers["Authorization"] = "Basic " + base64.b64encode(cred.encode("utf-8")).decode("ascii")
        netloc = parts.hostname + (":%d" % parts.port if parts.port else "")
        if ":" in parts.hostname:  # IPv6
            netloc = "[%s]" % parts.hostname + (":%d" % parts.port if parts.port else "")
        url = urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
    ctx = None
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Bild größer als %d MB" % (MAX_BYTES // (1024 * 1024)))
    return data


def load(url, icon_dir, ttl=60, verify=True):
    """Bild als Pillow-Bild (RGBA). url: http(s)-Adresse oder eigenes Bild aus Verwaltung > Symbole
    (Dateiname oder /icons/datei)."""
    if is_remote(url):
        src = io.BytesIO(fetch(url, ttl, verify))
    else:
        name = url[len("/icons/"):] if url.startswith("/icons/") else url
        name = name.split("?", 1)[0]
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValueError("ungültiger Bildname '%s'" % url)
        path = os.path.join(icon_dir, name)
        if path.lower().endswith(".svg"):
            from . import render
            src = io.BytesIO(render.icon_png(path, 800))
        else:
            src = path
    img = Image.open(src)
    if img.width * img.height > MAX_PIXELS:
        raise ValueError("Bild hat zu viele Pixel (%dx%d)" % img.size)
    img.load()
    img = ImageOps.exif_transpose(img)  # Handyfotos: Drehung aus den EXIF-Daten übernehmen
    return img.convert("RGBA")


def size_for(img, w, h):
    """Zielgröße: fehlt Breite oder Höhe (0), ergibt sie sich aus dem Seitenverhältnis."""
    if w and h:
        return w, h
    if w:
        return w, max(1, int(round(img.height * w / float(img.width))))
    if h:
        return max(1, int(round(img.width * h / float(img.height)))), h
    return img.width, img.height


def fit(img, w, h, mode="contain", bg=(255, 255, 255, 0)):
    """Auf genau w×h bringen. contain: ganz sichtbar, Rand bleibt frei (bg). cover: füllt, Überstand wird
    mittig abgeschnitten. fill: verzerrt auf w×h."""
    w, h = size_for(img, w, h)
    if (w, h) == img.size:
        return img
    if mode == "fill":
        return img.resize((w, h), Image.LANCZOS)
    if mode == "cover":
        return ImageOps.fit(img, (w, h), Image.LANCZOS)
    part = ImageOps.contain(img, (w, h), Image.LANCZOS)
    out = Image.new("RGBA", (w, h), bg)
    out.paste(part, ((w - part.width) // 2, (h - part.height) // 2))
    return out


def flatten(img, bg=(255, 255, 255)):
    """Transparenz auf Hintergrundfarbe legen (RGB)."""
    base = Image.new("RGBA", img.size, bg + (255,))
    return Image.alpha_composite(base, img).convert("RGB")


def encode(img, gray=False, bg=(255, 255, 255)):
    """Für den Browser: (bytes, mimetype). Fotos als JPEG, Bilder mit Transparenz und E-Ink als PNG."""
    buf = io.BytesIO()
    has_alpha = img.getextrema()[3][0] < 255
    if gray:
        flatten(img, bg).convert("L").save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "image/png"
    if has_alpha:
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "image/png"
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    return buf.getvalue(), "image/jpeg"

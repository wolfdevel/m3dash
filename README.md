# Smart-Home-Dashboard

Konfigurierbare Dashboards mit Benutzerverwaltung für Livewerte aus MQTT oder der FHEM-Datenbank und Verläufe aus FHEM-DbLog.
Läuft als ein Docker-Container (Portainer-Stack) und funktioniert auch auf alten Geräten
wie Kindle 4 (E-Ink) und iPad 2.

## Architektur

| Teil | Lösung | Warum |
|---|---|---|
| Webserver | Python 3.12, Flask, waitress (ein Prozess, mehrere Threads) | schlank, MQTT-Cache im Speicher |
| Seiten | serverseitig gerendertes HTML, CSS ohne Flexbox/Grid/Variablen | Kindle 4 (WebKit 533) und iOS 9 |
| Livewerte | MQTT-Client im Server hält den letzten Wert je Topic; Browser fragt alle *n* Sekunden per `XMLHttpRequest` (ES3-JavaScript) nach | keine WebSockets/fetch nötig; ohne JavaScript lädt die Seite per Meta-Refresh neu |
| Gauges, Diagramme | serverseitig als PNG (matplotlib), E-Ink in Graustufen | kein SVG/Canvas im Browser nötig |
| Quellen | Widgets wählen mit `"source"` einen Konnektor: MQTT-Broker oder FHEM-Datenbank (Tabelle `current`), weitere in der Verwaltung | wie `source` in evcc |
| Historie | lesende SQL-Abfrage auf die FHEM-Datenbank (MySQL/MariaDB, PostgreSQL, SQLite), frei konfigurierbar (`HISTORY_QUERY`) | Tabellenstruktur bleibt deine |
| Aktionen | Schaltflächen/Schalter senden per `POST` an den Server, der auf den Broker publiziert | Broker-Zugangsdaten bleiben im Server; funktioniert auch ohne JavaScript |
| Benutzer | eigene SQLite-DB im Volume `/data`, Rollen `viewer` / `operator` / `admin`, Dashboard-Freigaben je Benutzer | Kindle-Konto z. B. nur lesend |

Darstellung je Benutzer: Hell, Dunkel, E-Ink oder Automatisch (Kindle → E-Ink). Zum Testen `?theme=eink` an die URL hängen.

## Installation mit Portainer

1. Diesen Ordner in ein Git-Repository legen.
2. Portainer → *Stacks* → *Add stack* → *Repository*, Repository-URL angeben, Compose-Pfad `docker-compose.yml`.
3. Unter *Environment variables* mindestens setzen: `ADMIN_PASSWORD`, `MQTT_HOST`, ggf. `MQTT_USER`/`MQTT_PASSWORD`,
   `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `HISTORY_QUERY`.
4. *Deploy*. Danach `http://<docker-host>:8080` öffnen (anderer Port: `DASHBOARD_PORT` setzen) und als `admin` anmelden.

Alternativ auf dem Docker-Host: `docker compose up -d --build`.

## Konfiguration (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
|---|---|---|
| `DASHBOARD_PORT` | `8080` | Port, unter dem das Dashboard erreichbar ist (im Container: `PORT`) |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / zufällig (steht im Log) | erster Admin, nur beim ersten Start |
| `SECRET_KEY` | wird erzeugt und in `/data` gespeichert | signiert die Login-Cookies |
| `SESSION_DAYS` | `365` | wie lange „Angemeldet bleiben“ hält |
| `MQTT_HOST`, `MQTT_PORT` | `mqtt3`, `1883` | Broker |
| `MQTT_USER`, `MQTT_PASSWORD`, `MQTT_TLS` | leer, leer, `false` | Zugang |
| `MQTT_SUBSCRIBE` | `#` | kommagetrennte Abos, z. B. `zigbee2mqtt/#,tasmota/#` |
| `MQTT_COMMAND_PREFIX` | `m3dash/stat/` | Schalter und Buttons senden auf Präfix + eigenes Subtopic (`"name"` im Widget, sonst aus der Beschriftung) |
| `MQTT_PUBLISH_ALLOW` | `m3dash/stat/#` | nur auf diese Topics darf gesendet werden (wird beim Speichern und beim Senden geprüft) |
| `DB_BACKEND` | `mysql` | FHEM-Datenbank: `mysql` (auch MariaDB), `postgresql` oder `sqlite` |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | – , 3306/5432, `fhem` | Zugang zur FHEM-Datenbank (ein Nur-Lese-Benutzer reicht); mit `DB_HOST` entsteht die Quelle `fhem` |
| `DB_PATH` | – | nur SQLite: Pfad zur `fhem.db` im Container (Datei als Volume einbinden) |
| `CURRENT_INTERVAL` | `10` | Sekunden zwischen zwei Abfragen der Tabelle `current` |
| `CURRENT_QUERY` | siehe unten | SQL, das `(DEVICE, READING, VALUE, TIMESTAMP)` liefert |
| `HISTORY_QUERY` | siehe unten | SQL, das `(Zeitstempel, Wert)` liefert |
| `HISTORY_MAX_POINTS` | `600` | Diagramme werden auf so viele Punkte gemittelt |
| `CHART_CACHE_SECONDS` | `60` | wie lange ein gerendertes Diagramm wiederverwendet wird |
| `TZ` | `Europe/Vienna` | Zeitzone für Achsen und Protokoll |

### Quellen: MQTT und FHEM-Datenbank

Jedes Widget holt seinen Wert aus einer *Quelle*, ausgewählt mit `"source"` (ähnlich wie in evcc):

| Quelle | Woher | Angabe im Widget |
|---|---|---|
| `mqtt` (Standard) | Broker aus `MQTT_HOST` | `"topic"`, optional `"json_path"` |
| `fhem` | FHEM-Datenbank aus `DB_HOST`, Tabelle `current` | `"device"` + `"reading"`, oder kurz `"reading": "GERÄT:READING"` |
| eigene | unter *Verwaltung → Quellen* angelegt | je nach Typ wie oben |

```json
{"type": "value", "label": "Außen", "source": "fhem", "device": "Aussen", "reading": "temperature", "unit": "°C"}
{"type": "switch", "label": "Stehlampe", "source": "fhem", "reading": "Stehlampe:state", "name": "stehlampe"}
```

Ohne `"source"` bleibt alles wie bisher (MQTT), bestehende Dashboards funktionieren unverändert. Ein Schalter mit
FHEM-Quelle zeigt seinen Zustand aus `current` an und sendet weiterhin per MQTT auf `MQTT_COMMAND_PREFIX` + Name;
`on_value`/`off_value` vergleichen ohne Rücksicht auf Groß-/Kleinschreibung (FHEM meldet `on`, Zigbee2MQTT `ON`).

Die Tabelle `current` wird komplett gelesen, alle `CURRENT_INTERVAL` Sekunden (je Quelle einstellbar), aber nur
solange ein Dashboard mit Werten daraus offen ist. FHEM füllt `current` nur, wenn beim DbLog-Device
`DbLogType` auf `Current` oder `Current/History` steht. `stale_after` funktioniert auch hier, gemessen am
`TIMESTAMP` der Zeile.

Unter *Verwaltung → Quellen* lassen sich weitere FHEM-Datenbanken (MySQL/MariaDB, PostgreSQL, SQLite) und weitere
MQTT-Broker anlegen, mit eigenem Abfrageintervall und eigenem SQL. Die Quellen aus den Umgebungsvariablen (`mqtt`,
`fhem`) sind dort sichtbar, aber nur über den Stack änderbar. Passwörter eigener Quellen liegen in der App-Datenbank
im Volume `/data`. Unter *Verwaltung → Werte* sieht man je Quelle alle Topics bzw. Readings mit ihrem letzten Wert.

Der Datenbankbenutzer braucht Leserechte auf beide Tabellen, bei MariaDB z. B.:

```sql
GRANT SELECT ON fhem.current TO 'm3dash'@'%';
GRANT SELECT ON fhem.history TO 'm3dash'@'%';
```

### Historie aus FHEM (DbLog)

Standardmäßig liest das Dashboard die FHEM-Tabelle `history` der Quelle `fhem`. Im Diagramm-Widget wird eine Serie als
`"source": "GERÄT:READING"` angegeben, z. B. `"Wohnzimmer_Sensor:temperature"`. Eine andere FHEM-Datenbank wählt
man für das ganze Diagramm mit `"source"` auf Widget-Ebene, z. B. `{"type": "chart", "source": "fhem_keller", "series": [...]}`.

```sql
SELECT TIMESTAMP, VALUE FROM history
WHERE DEVICE = %(device)s AND READING = %(reading)s
  AND TIMESTAMP BETWEEN %(start)s AND %(end)s ORDER BY TIMESTAMP
```

`VALUE` ist in FHEM Text. Zahlen am Anfang werden übernommen (`21.5`, `21.5 °C`), Zustände wie
`on/off`, `open/closed`, `present/absent` werden zu 1/0 (gut für `"step": true`). Eigene Zuordnungen gehen
pro Serie mit `"map": {"heizen": 1, "aus": 0}`. Wer eine andere Abfrage braucht, setzt `HISTORY_QUERY`
(Platzhalter `%(source)s`, `%(device)s`, `%(reading)s`, `%(start)s`, `%(end)s`) oder pro Serie `"query"`.

Für schnelle Diagramme sollte es einen Index über `(DEVICE, READING, TIMESTAMP)` geben; FHEM legt ihn als
`Search_Idx` normalerweise selbst an.

### Hostnamen im Container

`mqtt3` (und der MariaDB-Host) müssen aus dem Container auflösbar sein. Laufen sie als Container auf demselben
Docker-Host, den Dashboard-Container in dasselbe Docker-Netz hängen; sonst die IP-Adresse eintragen.

## Dashboards konfigurieren

Verwaltung → Dashboards → *Neues Dashboard*. Die Konfiguration ist JSON; ein vollständiges Beispiel ist
vorausgefüllt (auch in `examples/wohnzimmer.json`), eine Kurzreferenz steht unter dem Editor.
Der Editor zeigt Zeilennummern und die aktuelle Zeile/Spalte. Bei einem JSON-Fehler springt er beim Speichern zur
betroffenen Zeile und markiert sie; Fehlermeldungen sind rot hinterlegt, Erfolgsmeldungen grün.
Nach dem Speichern bleiben Cursor und Bildlauf an der bisherigen Stelle.

Kommentare sind erlaubt und bleiben beim Speichern erhalten. Der Editor rückt beim Tippen und beim
Speichern automatisch ein; Zeilenumbrüche bleiben, wie sie sind:

```
{
  // Kommentar bis Zeilenende, # geht auch
  "columns": 3,
  "widgets": [
    { "type": "heading", "label": "Wohnzimmer" },
    /* auskommentiertes Widget:
    { "type": "value", "label": "Test", "topic": "test/wert" }
    */
  ]
}
```

Ein übriges Komma vor `]` oder `}` stört nicht (praktisch, wenn der letzte Eintrag auskommentiert ist).
Umrechnen: `"scale"` multipliziert den Zahlenwert von `value`, `gauge` und `bar` (auch im E-Paper-Bild) vor der
Anzeige, z.B. `0.001` für W → kW oder `-1`, um das Vorzeichen umzudrehen. `min`/`max`, `warn_above`/`warn_below` und
`decimals` gelten für den umgerechneten Wert:

```json
{"type": "value", "label": "PV", "topic": "evcc/site/pvPower", "scale": 0.001, "unit": "kW", "decimals": 1}
```

Unter *MQTT-Topics* sieht man alle Topics mit ihrem letzten Wert, um Topics und `json_path` zu finden.

Widget-Typen: `heading`, `value`, `text`, `gauge`, `bar`, `switch`, `button`, `chart`, `image`. Für E-Paper-Displays am
ESP32 gibt es zusätzlich den Block `"epaper"` (siehe [E-Paper-Display mit ESP32](#e-paper-display-mit-esp32-bmprohdaten)).

Diagramme: Jede Serie kann ihren eigenen Stil haben (`"style"`: `line`, `step`, `area`, `bar`, `points`) und mit
`"axis": "right"` auf eine zweite y-Achse rechts gelegt werden. Grenzen und Einheit: `ymin`/`ymax`/`unit` (links),
`y2min`/`y2max`/`unit2` (rechts).

Legende (`"legend"`): Standard ist `compact` wie in FHEM, die Namen stehen klein in Serienfarbe oben links im
Diagramm (auf E-Ink schwarz mit kurzem Linienmuster). `title` zeichnet den Titel des Widgets ins Bild und setzt die
Legende rechts daneben in dieselbe Zeile. Außerdem gibt es `top`, `bottom` (eigene Zeile über/unter dem Diagramm,
bricht bei langen Namen in mehrere Zeilen um), `inside` (mit Rahmen, freie Stelle) und `none`.

Diagramme auf dem Kindle: Flächen werden im E-Ink-Modus nur hellgrau hinterlegt, und
`"font_size"` stellt die Schrift im Diagramm ein. Das Bild wird in der tatsächlichen Breite der Karte gerendert.

### Bilder per URL

Das Widget `image` zeigt ein Bild von einer Adresse an, z.B. eine Wetterkarte, einen Kamera-Schnappschuss oder ein
Bild aus FHEM, in vorgegebener Größe:

```json
{"type": "image", "label": "Regenradar", "url": "https://example.org/radar.png",
 "img_width": 400, "img_height": 300, "fit": "contain", "refresh": 300, "width": 2}
```

| Feld | Wirkung |
|---|---|
| `url` | Bildadresse (`http://` oder `https://`) oder Dateiname eines Bildes aus Verwaltung → Symbole |
| `img_width`, `img_height` | Breite und Höhe in Pixeln. Nur eins davon angegeben: das andere ergibt sich aus dem Seitenverhältnis. Ist die Karte schmaler, wird das Bild verkleinert |
| `fit` | `contain` (Standard, ganzes Bild sichtbar, Rand bleibt frei), `cover` (füllt die Fläche, Überstand wird abgeschnitten), `fill` (verzerrt auf genau diese Größe) |
| `refresh` | alle so viele Sekunden neu laden (z.B. Kamera), Standard 0 = nur beim Seitenaufruf |
| `proxy: true` | der Server lädt das Bild, skaliert es und liefert es aus (siehe unten) |
| `verify_tls: false` | mit `proxy`: selbst signierte Zertifikate im Heimnetz akzeptieren |

`"width"` bleibt wie bei allen Widgets die Breite in Spalten, `"height"` die Mindesthöhe der Karte.

Ohne `proxy` lädt der Browser das Bild direkt von der Quelle. Mit `"proxy": true` holt es der Dashboard-Server,
bringt es auf genau `img_width` × `img_height` und liefert es für das E-Ink-Theme in Graustufen. Das lohnt sich für
den Kindle und alte Tablets (kein `object-fit`, oft kein aktuelles TLS), für Quellen, die nur der Server erreicht
(Kamera im internen Netz), und für Adressen mit Zugangsdaten wie `http://benutzer:passwort@kamera/snapshot.jpg`:
dann ist `proxy` automatisch an, und die Zugangsdaten gelangen nie in den Browser. Der Server merkt sich ein
geladenes Bild für `refresh` Sekunden (ohne `refresh` 5 Minuten).

### Größen und Symbole

Für kompakte Ansichten (z.B. Kindle) lässt sich die Darstellung je Dashboard und je Widget einstellen:

| Option | Wo | Wirkung |
|---|---|---|
| `"size"` | Dashboard oder Widget | `xs`, `s`, `m` (Standard), `l`, `xl`: Schrift, Abstände, Buttons, Balken, Gauge-Größe |
| `"font_size"` | Widget | Schriftgröße von Wert bzw. Button-Text in px |
| `"height"` | Widget | Mindesthöhe der Karte in px (bei Diagrammen die Bildhöhe) |
| `"frame": false` | Dashboard oder Widget | ohne Rahmen und Hintergrund |
| `"align"` | Widget | `left`, `center`, `right` |
| `"icon"`, `"icon_size"` | Widget | Symbol vor dem Wert bzw. im Button; bei Schaltern auch `"icon_on"`/`"icon_off"` |
| `"half": true` | Button, Schalter | halbe Höhe; zwei aufeinanderfolgende mit gleicher Breite teilen sich eine Zelle (oben/unten) |
| `"columns"` | Dashboard | bis zu 12 Spalten für feine Raster |
| `"mobile_stack": false` | Dashboard | auf schmalen Handys nicht alles untereinander stapeln |

Symbole lädt man unter *Verwaltung → Symbole* hoch (landen im Volume unter `/data/icons`) und verwendet sie mit
`"icon": "lampe.png"`. Eine volle URL geht auch, etwa ein Symbol aus FHEM. Für den Kindle am besten schwarze
PNG/GIF-Symbole auf transparentem Hintergrund. Hochgeladene SVG-Symbole liefert der Server als PNG in der
passenden Größe aus, damit sie auch auf Geräten ohne SVG (Android 2.x) und auf dem Kindle richtig erscheinen.
Schalter mit Symbol zeigen „an“ grau hinterlegt.

Rollo auf/ab übereinander: zwei Buttons mit `"half": true` direkt hintereinander landen in einer Zelle.

```json
{"type": "button", "label": "Rollo 1 auf", "name": "rollo1", "payload": "up",   "text": "Λ", "half": true},
{"type": "button", "label": "Rollo 1 ab",  "name": "rollo1", "payload": "down", "text": "V", "half": true}
```
Ein kompaktes Beispiel im Stil eines FHEM-Kindle-Dashboards steht in `examples/kindle.json`.

![Kompaktes Dashboard auf dem Kindle](docs/screenshot-kindle-kompakt.png)

Auf E-Ink-Geräten (Darstellung „E-Ink“) schiebt die Seite alle 15 Minuten für gut eine Sekunde eine ganz schwarze
Seite ein, wie der Kindle beim Umblättern. Das löscht die Schatten, die die laufenden Teil-Aktualisierungen
hinterlassen. Einstellbar je Dashboard mit `"eink_flash": <Minuten>`, `0` schaltet es ab. Hell und Dunkel
bleiben unberührt. Für den Kindle-Bildschirmschoner (Script im Ordner `kindle`) gilt stattdessen `SCHWARZ` in
dessen `config.sh`.

### Uhr in der Kopfzeile

Die Zeitanzeige neben dem Dashboard-Namen („Stand 14:05:09“) lässt sich je Dashboard mit dem Block `"clock"`
umstellen, etwa als Uhr in gleicher Größe wie der Name:

```json
"clock": {"format": "%a %d.%m.%Y %H:%M", "prefix": "", "size": "title"}
```

| Option | Standard | Wirkung |
|---|---|---|
| `"format"` | `"%H:%M:%S"` | Format wie bei `strftime`, z.B. `%Y-%m-%d %H:%M`; `%A`/`%a` (Wochentag) und `%B`/`%b` (Monat) auf Deutsch |
| `"prefix"` | `"Stand "` | Text davor, `""` = ohne |
| `"size"` | klein (12 px) | `"title"` = gleiche Schrift wie der Dashboard-Name (20 px, fett), oder Pixel (6–200) |
| `"font"` | Schrift der Seite | CSS-Schrift, z.B. `"Georgia, serif"` oder `"Courier New, monospace"` |
| `"bold"` | `false` | fett |

Kurzform nur für das Format: `"clock": "%H:%M"`. Die Anzeige wird bei jeder Abfrage (`"refresh"`, auf E-Ink ×3)
neu gesetzt; Sekunden im Format lohnen sich daher nur bei kurzem `"refresh"`. Die Uhrzeit kommt vom Server
(Zeitzone über `TZ` im Container). Im E-Paper-Bild gibt es dafür das Element `"time"` mit eigenem `"format"`;
auch dort erscheinen Wochentag und Monat jetzt auf Deutsch.

## E-Paper-Display mit ESP32 (BMP/Rohdaten)

Ein Dashboard kann zusätzlich (oder nur) einen Block `"epaper"` haben. Daraus zeichnet der Server ein reines
Schwarz-Weiß-Bild in fester Größe, das ein ESP32 mit Waveshare-Display einfach abholt. Das ersetzt den Umweg
FHEM-SVG-Vorlage → BMP: Werte kommen aus denselben Quellen wie bei den Widgets (MQTT oder FHEM-Datenbank),
gezeichnet wird ohne Kantenglättung, damit auf 1 Bit nichts ausfranst.

| Adresse | Inhalt |
|---|---|
| `/epaper/<kurzname>.bmp?token=…` | BMP, 1 Bit pro Pixel (Palette schwarz/weiß), für BMP-Lader wie in GxEPD2 |
| `/epaper/<kurzname>.bin?token=…` | Rohdaten: Zeilen von oben, 8 Pixel je Byte, höchstes Bit links, 1 = weiß. Genau das Pufferformat der Waveshare-/GxEPD2-Treiber |
| `/epaper/<kurzname>.png?token=…` | PNG in 8-Bit-Graustufen, z.B. als Bildschirmschoner für den Kindle (600×800) und als Vorschau |

Ohne Anmeldung gibt es das Bild nur mit dem `token` aus der Konfiguration (mindestens 16 Zeichen). Einen
zufälligen Token (32 Zeichen) gibt es unter *Verwaltung → Token* und direkt unter dem Dashboard-Editor. Angemeldet
geht es immer. Die Seite des Dashboards (`/d/<kurzname>`) zeigt eine vergrößerte Vorschau und für Admins die
fertigen Adressen. Jede Antwort hat ein `ETag`: schickt der ESP32 es als `If-None-Match` mit, kommt
`304 Not Modified`, solange sich das Bild nicht geändert hat, und das Display muss nicht neu zeichnen.

**Akkustand melden:** Hängt das Gerät beim Abruf mit Token `&batt=80` und optional `&charging=0` oder `1` an, sendet
m3dash die Werte per MQTT (retained) an `m3dash/stat/<kurzname>/battery` und `m3dash/stat/<kurzname>/charging`
(Präfix aus `MQTT_COMMAND_PREFIX`). Damit lässt sich z.B. eine schaltbare Steckdose zum Laden steuern, und der Stand
kann als `value` mit diesem Topic im Bild stehen. Andere Topics lassen sich je Dashboard im Block `"epaper"` festlegen,
z.B. `"battery_topic": "m3dash/stat/flur/akku"` und `"charging_topic": "m3dash/stat/flur/laedt"`. Sie müssen zu
`MQTT_PUBLISH_ALLOW` passen.

```json
{
  "widgets": [],
  "epaper": {
    "width": 400, "height": 300, "rotate": 0, "token": "langer-zufaelliger-text-1234",
    "elements": [
      {"type": "time", "x": 4, "y": 2, "format": "%d.%m.%Y %H:%M", "font_size": 26, "bold": true},
      {"type": "line", "x1": 0, "y1": 33, "x2": 399, "y2": 33, "width": 2},
      {"type": "text", "x": 4, "y": 36, "text": "Aussen", "font_size": 15, "bold": true},
      {"type": "value", "x": 12, "y": 54, "source": "fhem", "device": "Wetter", "reading": "temperature",
       "unit": "°C", "decimals": 1, "font_size": 20, "bold": true},
      {"type": "icon", "x": 264, "y": 54, "icon": "sonne.png", "size": 24},
      {"type": "chart", "x": 0, "y": 156, "w": 400, "h": 144, "hours": 24, "grid_hours": 6,
       "series": [{"source": "Wetter:temperature", "width": 2}]}
    ]
  }
}
```

Ein vollständiges Beispiel im Stil der bisherigen FHEM-Vorlage steht in `examples/epaper.json`.
`examples/kindle-bildschirmschoner.json` baut den FHEM-Kindle-Bildschirm nach (Uhrzeit groß, zwei Temperaturen mit
Luftfeuchte): gezeichnet quer mit 800×600 und `"rotate": 270`, ausgeliefert als 600×800-PNG für den Kindle 4.

![E-Paper-Bild 400×300](docs/screenshot-epaper.png)

Block `"epaper"`: `width`, `height` (Pixel, wie gezeichnet), `rotate` (0/90/180/270, im Uhrzeigersinn, wenn das
Display hochkant eingebaut ist), `invert` (Schwarz/Weiß tauschen), `font` (`sans`, `mono`, `serif` oder eine
TTF-Datei, die man unter Verwaltung → Symbole hochlädt), `token`.

Elemente (Koordinaten in Pixeln, `x`/`y` = linke obere Ecke, `"color": "white"` zeichnet weiß, z.B. auf einer
schwarzen Fläche):

| Typ | Felder |
|---|---|
| `text` | `text`, `font_size`, `bold`, `font`, `align` (`left`/`center`/`right`, bezogen auf `x`) |
| `value` | wie das Widget `value`: `source`, `topic` bzw. `device`+`reading`, `json_path`, `scale`, `unit`, `decimals`, `map`, dazu `prefix` und die Schriftfelder von `text` |
| `time` | `format` (strftime, Standard `%d.%m.%Y %H:%M`, Zeitzone aus `TZ`) und Schriftfelder |
| `line` | `x1`, `y1`, `x2`, `y2`, `width` |
| `rect` | `w`, `h`, `width` (Rahmenstärke), `fill: true` (gefüllt) |
| `icon` | `icon` (Dateiname aus Verwaltung → Symbole, PNG/GIF/SVG), `size` (Höhe), `threshold` (ab welcher Helligkeit weiß, Standard 128) |
| `image` | Bild per URL (`http(s)://…` oder Dateiname aus Verwaltung → Symbole), `w`, `h` (eins davon reicht, das andere folgt aus dem Seitenverhältnis), `fit` (`contain`/`cover`/`fill`), `dither` (Standard an: Fotos mit Punktraster, für Grafiken `false`), `threshold` (bei `dither: false`, Standard 128), `invert`, `refresh` (Sekunden, so lange gilt das geladene Bild, Standard 300), `verify_tls: false` |
| `bar` | Füllstand: Quelle wie `value`, `w`, `h`, `min`, `max`, `vertical: true` |
| `chart` | Verlauf aus der FHEM-Datenbank: `w`, `h`, `hours`, `series` (`source` "GERÄT:READING", `style` `line`/`step`/`dotted`/`area`, `width`, `axis` `left`/`right`, `minmax: false`), `ymin`/`ymax`, `y2min`/`y2max`, `minmax` (Höchst-/Tiefstwert markieren, Standard an), `grid_hours` (Punktlinien zu vollen Stunden), `smooth` (gleitender Mittelwert in Minuten), `frame`, `font_size`, `decimals` |

| `button` | Taste zum Antippen (Touch-Display): `w`, `h`, `label`, `name` (Subtopic) bzw. `command_topic`, `payload`, optional `icon`, `size` (Symbolhöhe), `radius` (Ecken, Standard 8), `width` (Rahmen, 0 = ohne), Schriftfelder; mit `topic` bzw. `device`+`reading` steht zusätzlich der Wert in der Taste |
| `switch` | Schalter zum Antippen: wie `button`, Zustand aus `topic` bzw. `device`+`reading` (Standard: das Sende-Topic), `on_value`/`off_value`, `payload_on`/`payload_off`, `text_on`/`text_off`, `show_text`. Eingeschaltet wird die Fläche schwarz gefüllt |

### Bedienen per Touch

Mit `button`- und `switch`-Elementen wird das Bild zur Bedienoberfläche. Das Gerät schickt nur die Stelle, die
angetippt wurde, der Server sucht die Taste dort und sendet den Befehl per MQTT, genau wie ein Schalter im Browser:

```
POST /epaper/<kurzname>/touch?token=…   x=…&y=…   (Pixel wie auf dem Display, also nach "rotate")
→ {"ok": true, "hit": 11, "label": "Stehlampe", "box": {"x": 198, "y": 374, "w": 180, "h": 74},
   "msg": "Gesendet: Stehlampe", "redraw_ms": 1500}
```

`box` ist die Fläche der Taste auf dem Display (für eine sofortige Rückmeldung am Gerät), `redraw_ms` sagt, wie
lange das Gerät warten soll, bevor es das Bild neu holt (bis die Rückmeldung per MQTT da ist). Ohne Treffer kommt
`"hit": null`. Schalten mit dem Token geht nur, wenn im Block `"epaper"` zusätzlich `"touch": true` steht, denn der
Token steckt im Gerät. Weitere Felder im Block: `touch_margin` (so viele Pixel neben einer Taste zählen noch als
Treffer, Standard 8) und `redraw_ms` (Standard 1500). Angemeldet als Bediener oder Admin kann man in der Vorschau
unter `/d/<kurzname>` direkt auf die Tasten klicken. Das Senden landet wie gewohnt im Protokoll (Benutzer
`epaper:<kurzname>`).

Vorlage für das LilyGO T5 4,7" (960×540) mit zwei Reihen Tasten: `examples/epaper-t5-touch.json`, der passende
Arduino-Sketch liegt in [wolfdevel/m3dash_epd_t5](https://github.com/wolfdevel/m3dash_epd_t5).

![LilyGO T5 mit Tasten](docs/screenshot-epaper-t5.png)

Der Arduino-Sketch für einen **Wemos/LOLIN D1 mini (ESP8266)** mit Waveshare 4,2" (400×300) liegt im eigenen
Repository [wolfdevel/m3dash_epd](https://github.com/wolfdevel/m3dash_epd) (Verdrahtung und Einrichtung im dortigen README).

Das Script für einen **Kindle 4** (WLAN, Bildabruf, Akkumeldung, Autostart) liegt im Ordner [kindle](kindle/README.md).

Verläufe glätten: `"smooth": 30` am `chart` (oder an einer einzelnen Serie) bildet einen gleitenden Mittelwert
über 30 Minuten. Das nimmt Sensorrauschen und die Treppen heraus, die bei 0,1-Grad-Schritten auf wenigen Pixeln
Höhe entstehen. Die Min/Max-Markierung bezieht sich dann auf die geglättete Kurve.

## Lokale Entwicklung

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DATA_DIR=./data MQTT_HOST=127.0.0.1 ADMIN_PASSWORD=test1234 PORT=8080 .venv/bin/python wsgi.py
```

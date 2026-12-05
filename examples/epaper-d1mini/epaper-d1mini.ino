/*
  m3dash E-Paper-Client für Wemos/LOLIN D1 mini (ESP8266) + Waveshare 4,2" (400x300, schwarz/weiß)

  Holt /epaper/<kurzname>.bin vom m3dash, schreibt es in den Speicher des Displays und schläft dann.
  Das Bild wird in kleinen Stücken (20 Zeilen) übertragen, der D1 mini braucht also keinen 15-KB-Puffer.
  Hat sich das Bild nicht geändert (ETag gleich), antwortet m3dash mit 304 und das Display bleibt, wie es ist.

  Bibliotheken (Arduino-IDE, Bibliotheksverwalter): "GxEPD2" von Jean-Marc Zingg (installiert Adafruit GFX mit)
  Board: "LOLIN(WEMOS) D1 R2 & mini" (ESP8266-Boardpaket)

  Verdrahtung (Standard von GxEPD2 für ESP8266):
    Display  D1 mini
    VCC      3V3
    GND      G
    DIN      D7 (MOSI)
    CLK      D5 (SCK)
    CS       D8
    DC       D3
    RST      D4
    BUSY     D2
  Für Deep Sleep zusätzlich D0 mit RST des D1 mini verbinden (sonst wacht er nicht auf).
  Hinweis: Zum Flashen die Brücke D0-RST kurz trennen, falls das Hochladen hängt.
*/
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <GxEPD2_BW.h>

// ---- Einstellungen ------------------------------------------------------------------------
const char* WLAN_SSID     = "MEIN-WLAN";
const char* WLAN_PASSWORT = "geheim";
// Adresse aus der Vorschau-Seite des Dashboards (als Admin angemeldet) kopieren, mit .bin am Ende:
const char* BILD_URL      = "http://192.168.1.10:8080/epaper/epaper.bin?token=HIER-DEIN-TOKEN";
const uint32_t SCHLAF_MINUTEN = 5;   // wie oft das Bild geholt wird

// Display-Typ: Waveshare 4,2" gibt es in zwei Versionen. Steht auf der Rückseite "V2" oder ist es
// ein neueres Modul, die zweite Zeile nehmen, sonst die erste.
GxEPD2_BW<GxEPD2_420, 8> display(GxEPD2_420(/*CS=D8*/ SS, /*DC=D3*/ 0, /*RST=D4*/ 2, /*BUSY=D2*/ 4));
// GxEPD2_BW<GxEPD2_420_GDEY042T81, 8> display(GxEPD2_420_GDEY042T81(/*CS=D8*/ SS, /*DC=D3*/ 0, /*RST=D4*/ 2, /*BUSY=D2*/ 4));
// ------------------------------------------------------------------------------------------

const int BREITE = 400, HOEHE = 300;
const int BYTES_JE_ZEILE = BREITE / 8;   // 50
const int ZEILEN_JE_STUECK = 20;         // 20 x 50 = 1000 Byte Puffer

// ETag des zuletzt gezeigten Bildes; liegt im RTC-Speicher und übersteht so den Deep Sleep
struct RtcDaten { uint32_t magic; char etag[40]; };
RtcDaten rtc;
const uint32_t MAGIC = 0x6D336470;  // "m3dp"

void schlafen() {
  display.hibernate();
  WiFi.disconnect(true);
  ESP.deepSleep(SCHLAF_MINUTEN * 60ULL * 1000000ULL);
}

bool liesGenau(WiFiClient* s, uint8_t* ziel, size_t anzahl) {
  size_t gelesen = 0;
  unsigned long start = millis();
  while (gelesen < anzahl && millis() - start < 15000) {
    int n = s->read(ziel + gelesen, anzahl - gelesen);
    if (n > 0) { gelesen += n; start = millis(); } else { delay(5); }
  }
  return gelesen == anzahl;
}

void setup() {
  Serial.begin(115200);
  Serial.println();

  ESP.rtcUserMemoryRead(0, (uint32_t*)&rtc, sizeof(rtc));
  if (rtc.magic != MAGIC) { rtc.magic = MAGIC; rtc.etag[0] = 0; }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WLAN_SSID, WLAN_PASSWORT);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - start > 20000) { Serial.println("WLAN nicht erreichbar"); schlafen(); }
    delay(200);
  }

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(15000);
  http.begin(client, BILD_URL);
  const char* kopf[] = {"ETag"};
  http.collectHeaders(kopf, 1);
  if (rtc.etag[0]) http.addHeader("If-None-Match", rtc.etag);

  int code = http.GET();
  Serial.printf("HTTP %d\n", code);
  if (code == 200 && http.getSize() == BYTES_JE_ZEILE * HOEHE) {
    // Waveshare-Module mit eigener Reset-Schaltung brauchen den kurzen Reset-Puls (2 ms, true)
    display.init(115200, true, 2, false);
    WiFiClient* stream = http.getStreamPtr();
    static uint8_t puffer[BYTES_JE_ZEILE * ZEILEN_JE_STUECK];
    bool ok = true;
    for (int y = 0; y < HOEHE && ok; y += ZEILEN_JE_STUECK) {
      int zeilen = min(ZEILEN_JE_STUECK, HOEHE - y);
      ok = liesGenau(stream, puffer, BYTES_JE_ZEILE * zeilen);
      if (ok) display.writeImage(puffer, 0, y, BREITE, zeilen);  // 1 = weiß, wie m3dash liefert
    }
    if (ok) {
      display.refresh(false);  // ganzes Display neu zeichnen
      strlcpy(rtc.etag, http.header("ETag").c_str(), sizeof(rtc.etag));
      ESP.rtcUserMemoryWrite(0, (uint32_t*)&rtc, sizeof(rtc));
      Serial.println("Bild aktualisiert");
    } else {
      Serial.println("Übertragung abgebrochen");
    }
  } else if (code == 304) {
    Serial.println("Bild unverändert");
  } else if (code == 403) {
    Serial.println("Token falsch oder fehlt");
  } else if (code == 200) {
    Serial.printf("Falsche Bildgröße: %d Byte, erwartet %d (400x300, rotate beachten)\n",
                  http.getSize(), BYTES_JE_ZEILE * HOEHE);
  }
  http.end();
  schlafen();
}

void loop() {}

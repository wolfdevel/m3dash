# m3dash auf dem Kindle 4 (NT)

Zeigt ein E-Paper-Dashboard aus m3dash bildschirmfüllend auf einem Kindle 4 (ohne Touch, Firmware 4.1.4) an.
Getestet auf einem D01100 mit Jailbreak und Root-Shell.

- Holt das Bild `/epaper/<kurzname>.png?token=…` einmal pro Minute, kurz nach dem Minutenwechsel des Servers.
- Meldet dabei Akkustand und Ladezustand (`&batt`, `&charging`). m3dash gibt beides per MQTT weiter, siehe
  [README](../README.md), Abschnitt „E-Paper-Display“.
- Verbindet das WLAN selbst über `wpa_cli` und `udhcpc`, auch wenn Amazons Dienst `wifid` abstürzt. Das
  Standard-Gateway kommt aus DHCP, der Server darf also in einem anderen Netz oder VLAN stehen.
- Zeichnet nur neu, wenn sich das Bild geändert hat. Jedes `VOLL_ALLE`-te neue Bild (Standard 15) kommt mit einer
  ganz schwarzen Seite davor und vollem Blitz, wie beim Umblättern am Kindle (gegen Schatten). `SCHWARZ=0` in
  `config.sh` lässt die schwarze Seite weg.

## Einrichten

1. In m3dash ein Dashboard mit `"epaper"`-Block anlegen: 600×800, oder quer mit 800×600 und `"rotate": 270`
   (Vorlage: [kindle-bildschirmschoner.json](../examples/kindle-bildschirmschoner.json)).
2. `onlinescreensaver/bin/config.sh` ausfüllen: WLAN-Name, WLAN-Passwort und Bildadresse mit Token. Das Passwort
   liegt danach im Klartext auf dem Kindle. Die ausgefüllte Datei nicht ins Repository einchecken.
3. Den Ordner `onlinescreensaver` (mit `schwarz.png`) auf dem Kindle nach `extensions/` kopieren. Ein vorhandenes Script
   „Online Screensaver“ vorher umbenennen.
4. Autostart. War das alte „Online Screensaver“ schon aktiv, ist er vorhanden. Sonst `autostart` per USB in den
   Hauptordner des Kindles kopieren und in der Root-Shell:

   ```
   mntroot rw
   cd /etc/init.d
   cp /mnt/us/autostart onlinescreensaver
   chmod 755 onlinescreensaver
   cd /etc/rc5.d
   ln -s ../init.d/onlinescreensaver S99onlinescreensaver
   mntroot ro
   reboot
   ```

   Die Datei `autostart` ist nicht am Gerät getestet, getestet ist der vorhandene Autostart des alten Scripts.

Nach dem Start bleibt die normale Oberfläche noch `START_WARTEN` Sekunden (Standard 60), dann erscheint das Dashboard.

## Bedienen

| Was | Wie |
|---|---|
| Zurück zur normalen Oberfläche (auch für KUAL und USB-Zugriff) | `touch /mnt/us/M3DASH_AUS`, 1 bis 2 Minuten warten |
| Dashboard wieder einschalten | `rm /mnt/us/M3DASH_AUS`, dann `reboot` |
| Log ansehen | `cat /tmp/m3dash.log` |

Im Log stehen IP, Gateway und der Grund, wenn der Bildabruf scheitert. Die Uhrzeit darin ist die des Kindles.

| Meldung im Log | Ursache |
|---|---|
| `Code 7`, `Code 28` | Server nicht erreichbar: Adresse, Port oder Firewall prüfen |
| `Code 22 … 403` | Token falsch |
| `Code 22 … 404` | Kurzname falsch |
| `WLAN-Anmeldung nicht geschafft` | WLAN-Name oder Passwort falsch, oder kein 2,4-GHz-Netz mit WPA2 in Reichweite |

Das Gerät schläft nicht und braucht deshalb regelmäßig Strom, z.B. über eine Steckdose, die nach dem gemeldeten
Akkustand schaltet. Ein gesperrter Internetzugang ist sinnvoll: Gebraucht wird nur m3dash.

#!/bin/sh
# Startpunkt: wird beim Booten von /etc/init.d/onlinescreensaver aufgerufen.
# Kopiert alles ins RAM, damit der USB-Speicher jederzeit frei ist.
QUELLE=/mnt/us/extensions/onlinescreensaver/bin
[ -f $QUELLE/m3dash.sh ] || QUELLE=$(dirname "$0")
tr -d '\r' < $QUELLE/config.sh > /tmp/m3dash.conf
tr -d '\r' < $QUELLE/m3dash.sh > /tmp/m3dash.sh
cp $QUELLE/schwarz.png /tmp/m3dash.schwarz.png 2>/dev/null
cd /
exec /bin/sh /tmp/m3dash.sh

#!/bin/sh
# m3dash-Display fuer Kindle 4 (NT): WLAN ohne wifid verbinden, Bild holen,
# anzeigen, Akkustand mitsenden. Log: /tmp/m3dash.log
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH
export PATH
. /tmp/m3dash.conf

LOG=/tmp/m3dash.log
BILD=/tmp/m3dash.png
KOPF=/tmp/m3dash.kopf
SCHWARZBILD=/tmp/m3dash.schwarz.png
AUS=/mnt/us/M3DASH_AUS
DHCP=/tmp/m3dash.dhcp
W="wpa_cli -i wlan0"

log() {
	echo "$(date '+%d.%m. %H:%M:%S') $*" >> $LOG
	if [ $(wc -l < $LOG) -gt 600 ]; then
		tail -n 300 $LOG > $LOG.neu
		mv $LOG.neu $LOG
	fi
}

wlan_ok() {
	$W status 2>/dev/null | grep -q "wpa_state=COMPLETED" || return 1
	ifconfig wlan0 2>/dev/null | grep -q "inet addr"
}

# Eigenes DHCP-Script: das vom Kindle setzt kein Standard-Gateway (macht sonst
# wifid), ohne das ist ein Server in einem anderen Netz/VLAN nicht erreichbar.
cat > $DHCP <<'ENDE'
#!/bin/sh
case "$1" in
	bound|renew)
		ifconfig $interface $ip netmask ${subnet:-255.255.255.0}
		while route del default 2>/dev/null; do :; done
		for GW in $router; do
			route add default gw $GW dev $interface
			break
		done
		;;
esac
exit 0
ENDE
chmod 755 $DHCP

adresse_holen() {
	udhcpc -i wlan0 -n -q -s $DHCP >/dev/null 2>&1
}

netz_info() {
	IPADR=$(ifconfig wlan0 | sed -n 's/.*inet addr:\([0-9.]*\).*/\1/p')
	GATEWAY=$(route -n | awk '$1 == "0.0.0.0" {print $2}' | head -n 1)
	log "IP ${IPADR:-keine}, Gateway ${GATEWAY:-keines}"
}

wlan_verbinden() {
	log "WLAN verbinden"
	if [ "$(lipc-get-prop com.lab126.cmd wirelessEnable 2>/dev/null)" != "1" ]; then
		lipc-set-prop com.lab126.cmd wirelessEnable 1
		sleep 10
	fi
	# wifid stuerzt auf diesem Geraet staendig ab und stoert die Verbindung
	/etc/init.d/wifid stop >/dev/null 2>&1
	sleep 2
	killall -STOP wifid 2>/dev/null
	ifconfig wlan0 up 2>/dev/null
	if ! $W status >/dev/null 2>&1; then
		/etc/init.d/wpa_supplicant start >/dev/null 2>&1
		sleep 5
	fi
	$W remove_network all >/dev/null 2>&1
	ID=$($W add_network 2>/dev/null | tail -n 1)
	case "$ID" in
		""|*[!0-9]*) log "add_network fehlgeschlagen: $ID"; return 1 ;;
	esac
	$W set_network $ID ssid "\"$WLAN_NAME\"" >/dev/null
	$W set_network $ID key_mgmt WPA-PSK >/dev/null
	if ! $W set_network $ID psk "\"$WLAN_PASS\"" | grep -q OK; then
		log "WLAN-Passwort nicht angenommen (8 bis 63 Zeichen?)"
		return 1
	fi
	$W select_network $ID >/dev/null
	N=0
	while [ $N -lt 20 ]; do
		sleep 2
		if $W status 2>/dev/null | grep -q "wpa_state=COMPLETED"; then
			adresse_holen
			if wlan_ok; then log "WLAN verbunden"; netz_info; return 0; fi
			log "keine IP-Adresse erhalten"
			return 1
		fi
		N=$(($N + 1))
	done
	log "WLAN-Anmeldung nicht geschafft"
	return 1
}

akku_lesen() {
	STAND=$(powerd_test -s 2>/dev/null)
	BATT=$(echo "$STAND" | awk -F: '/Battery Level/ {print $2}' | sed 's/[^0-9]//g')
	[ -n "$BATT" ] || BATT=$(gasgauge-info -c 2>/dev/null | sed 's/[^0-9]//g')
	ZUSATZ=""
	[ -n "$BATT" ] && ZUSATZ="&batt=$BATT"
	case "$(echo "$STAND" | grep -i '^Charging')" in
		*[Yy]es*) ZUSATZ="$ZUSATZ&charging=1" ;;
		*[Nn]o*) ZUSATZ="$ZUSATZ&charging=0" ;;
	esac
}

bild_holen() {
	rm -f $BILD $KOPF
	if which curl >/dev/null 2>&1; then
		curl -s -f --connect-timeout 10 -m 30 -D $KOPF -o $BILD "$BILD_URL$ZUSATZ"
	else
		wget -q -O $BILD "$BILD_URL$ZUSATZ"
	fi
	CODE=$?
	[ $CODE -eq 0 ] && [ -s $BILD ]
}

fehlertext() {
	case $CODE in
		6) echo "Servername unbekannt, IP verwenden" ;;
		7) echo "Server nicht erreichbar (Netz, Firewall oder Port)" ;;
		22) echo "Server lehnt ab: $(head -n 1 $KOPF 2>/dev/null | tr -d '\r')" ;;
		28) echo "Zeitueberschreitung (Firewall?)" ;;
		*) echo "siehe curl-Fehlercodes" ;;
	esac
}

# Bis kurz nach dem naechsten Minutenwechsel des Servers warten
warten() {
	SEK=$(sed -n 's/^[Dd]ate:.*:\([0-9][0-9]\) GMT.*/\1/p' $KOPF 2>/dev/null | tail -n 1)
	SEK=${SEK#0}
	PAUSE=$(($INTERVALL * 60 + 2 - ${SEK:-2}))
	[ $PAUSE -lt 10 ] && PAUSE=$(($PAUSE + 60))
	sleep $PAUSE
}

# Ganz schwarze Seite, dann das Bild mit vollem Blitz: loescht Schatten
voll_zeichnen() {
	if [ "${SCHWARZ:-1}" = "1" ] && [ -s $SCHWARZBILD ]; then
		eips -f -g $SCHWARZBILD >/dev/null
		sleep 1
	fi
	eips -f -g $BILD >/dev/null
}

beenden() {
	log "Ausschalter gefunden, normale Oberflaeche startet"
	lipc-set-prop com.lab126.powerd preventScreenSaver 0
	/etc/init.d/framework start
	killall -CONT wifid 2>/dev/null
	/etc/init.d/wifid start
	exit 0
}

# --- Start -----------------------------------------------------------------
if [ -f $AUS ]; then
	log "M3DASH_AUS vorhanden, nichts zu tun"
	exit 0
fi
log "Start, Akku wird gemeldet, Intervall $INTERVALL min"
sleep $START_WARTEN
[ -f $AUS ] && exit 0

/etc/init.d/framework stop >/dev/null 2>&1
lipc-set-prop com.lab126.powerd preventScreenSaver 1

FEHLER=0
ZAEHLER=0
RUNDEN=0
LETZTES=""
# Beim Start immer selbst verbinden, damit auch das Gateway stimmt
wlan_verbinden

while true; do
	[ -f $AUS ] && beenden
	lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
	killall -STOP wifid 2>/dev/null   # falls der Waechter ihn neu gestartet hat
	wlan_ok || wlan_verbinden
	# Adresse rechtzeitig erneuern (etwa alle 6 Stunden)
	RUNDEN=$(($RUNDEN + $INTERVALL))
	if [ $RUNDEN -ge 360 ]; then RUNDEN=0; adresse_holen; fi

	akku_lesen
	if bild_holen; then
		[ $FEHLER -gt 0 ] && log "Bild kommt wieder"
		if [ $FEHLER -ge 5 ]; then ZAEHLER=0; LETZTES=""; fi
		FEHLER=0
		SUMME=$(md5sum < $BILD)
		if [ "$SUMME" != "$LETZTES" ]; then
			if [ $ZAEHLER -eq 0 ]; then
				voll_zeichnen
			else
				eips -g $BILD >/dev/null
			fi
			ZAEHLER=$((($ZAEHLER + 1) % $VOLL_ALLE))
			LETZTES=$SUMME
		fi
		warten
	else
		FEHLER=$(($FEHLER + 1))
		log "Bildabruf fehlgeschlagen ($FEHLER), Code $CODE: $(fehlertext)"
		[ $FEHLER -eq 5 ] && eips 1 38 "Keine Verbindung zu m3dash" >/dev/null
		# WLAN meldet "verbunden", es kommt aber nichts an: neu verbinden
		[ $(($FEHLER % 5)) -eq 0 ] && wlan_verbinden
		sleep 30
	fi
done

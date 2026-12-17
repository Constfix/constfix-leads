#!/bin/sh
# Renders /etc/asterisk-templates/*.conf.tmpl with Ray's SIP keys from /run/constfix/secrets.env (never echoed) and
# starts Asterisk in the foreground. Refuses to start without the keys.
set -eu
SECRETS=/run/constfix/secrets.env
for k in SIP_SERVER SIP_USER SIP_PASSWORD SIP_CALLER_ID ASTERISK_ARI_PASSWORD; do
  v=$(grep -E "^${k}=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- || true)
  if [ -z "$v" ]; then echo "AI calls: $k missing on the Settings page - Asterisk not started" >&2; sleep 300; exit 1; fi
  export "$k=$v"
done
case "$SIP_CALLER_ID" in *2081448113*) echo "AI calls: 020 8144 8113 is never used" >&2; sleep 3600; exit 1;; esac
# TC1 17 Dec: the caller ID goes out as +E.164 with no spaces (Settings allows '+44 20 ...'; Telnyx rejects anything
# else: '403 Caller Origination Number is Invalid D35'). 00... and a UK 0... become +...
CID=$(printf '%s' "$SIP_CALLER_ID" | tr -cd '0-9+')
case "$CID" in +*) ;; 00*) CID="+${CID#00}";; 0*) CID="+44${CID#0}";; *) CID="+$CID";; esac
SIP_CALLER_ID="$CID"; export SIP_CALLER_ID
# The From header's user: Telnyx (and most trunks) shows it as the caller ID, so it is the caller ID itself - the SIP
# username there made Telnyx refuse the call (D35). SIP_FROM_USER=username in secrets.env keeps the old way for a
# switchboard that wants its login in From.
SIP_FROM_USER=$(grep -E "^SIP_FROM_USER=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- | tr 'A-Z' 'a-z' || true)
case "$SIP_FROM_USER" in username) SIP_FROM_USER="$SIP_USER";; *) SIP_FROM_USER="$SIP_CALLER_ID";; esac
# UDP (default) or TCP to the provider (Settings 'AI calls: SIP transport'); TCP adds ;transport=tcp to the URIs
SIP_TRANSPORT=$(grep -E "^SIP_TRANSPORT=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- | tr 'A-Z' 'a-z' || true)
case "$SIP_TRANSPORT" in tcp) SIP_URI_SUFFIX=";transport=tcp";; *) SIP_TRANSPORT=udp; SIP_URI_SUFFIX="";; esac
# Register the line (default yes) - or not (Settings 'AI calls: register the line' = no): a trunk that authenticates
# outbound calls without a registration (e.g. a Telnyx credential connection) then never sees this box as a phone
SIP_REGISTER=$(grep -E "^SIP_REGISTER=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- | tr 'A-Z' 'a-z' || true)
# LOOPBACK 17 Dec: Settings 'AI calls: robot test calls ring back in' (default no): yes keeps the identify block, so
# the provider's calls reach constfix-in (only Sarah's own robot test call is answered there; the rest stay busy)
SIP_ROBOT_INBOUND=$(grep -E "^SIP_ROBOT_INBOUND=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- | tr 'A-Z' 'a-z' || true)
SIP_SERVER_HOST=${SIP_SERVER%%:*}
# a value may hold sed's special characters (a generated password with & or |): escaped before use
esc() { printf '%s' "$1" | sed -e 's/[\\/&|]/\\&/g'; }
for f in /etc/asterisk-templates/*.conf.tmpl; do
  out="/etc/asterisk/$(basename "$f" .tmpl)"
  sed -e "s|@SIP_SERVER@|$(esc "$SIP_SERVER")|g" -e "s|@SIP_USER@|$(esc "$SIP_USER")|g" \
      -e "s|@SIP_PASSWORD@|$(esc "$SIP_PASSWORD")|g" -e "s|@SIP_CALLER_ID@|$(esc "$SIP_CALLER_ID")|g" \
      -e "s|@ASTERISK_ARI_PASSWORD@|$(esc "$ASTERISK_ARI_PASSWORD")|g" \
      -e "s|@SIP_FROM_USER@|$(esc "$SIP_FROM_USER")|g" -e "s|@SIP_TRANSPORT@|$SIP_TRANSPORT|g" -e "s|@SIP_URI_SUFFIX@|$SIP_URI_SUFFIX|g" \
      -e "s|@SIP_SERVER_HOST@|$(esc "$SIP_SERVER_HOST")|g" "$f" > "$out"
  if [ "$SIP_REGISTER" = "no" ]; then sed -i '/^;REG-BEGIN/,/^;REG-END/d' "$out"; fi
  if [ "$SIP_ROBOT_INBOUND" != "yes" ]; then sed -i '/^;INBOUND-BEGIN/,/^;INBOUND-END/d' "$out"; fi
  chmod 600 "$out"
done
for f in /etc/asterisk-templates/*.conf; do cp "$f" /etc/asterisk/; done
exec asterisk -f -U asterisk -G asterisk 2>/dev/null || exec asterisk -f

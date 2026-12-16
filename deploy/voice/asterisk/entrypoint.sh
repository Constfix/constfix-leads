#!/bin/sh
# Renders /etc/asterisk-templates/*.conf.tmpl with Ray's SIP keys from /run/constfix/secrets.env (never echoed) and
# starts Asterisk in the foreground. Refuses to start without the keys.
set -eu
SECRETS=/run/constfix/secrets.env
for k in SIP_SERVER SIP_USER SIP_PASSWORD SIP_CALLER_ID ASTERISK_ARI_PASSWORD; do
  v=$(grep -E "^${k}=" "$SECRETS" 2>/dev/null | head -1 | cut -d= -f2- || true)
  if [ -z "$v" ]; then echo "AI calls: $k missing on the Settings page - Asterisk not started" >&2; sleep 3600; exit 1; fi
  export "$k=$v"
done
case "$SIP_CALLER_ID" in *2081448113*) echo "AI calls: 020 8144 8113 is never used" >&2; sleep 3600; exit 1;; esac
for f in /etc/asterisk-templates/*.conf.tmpl; do
  out="/etc/asterisk/$(basename "$f" .tmpl)"
  sed -e "s|@SIP_SERVER@|$SIP_SERVER|g" -e "s|@SIP_USER@|$SIP_USER|g" -e "s|@SIP_PASSWORD@|$SIP_PASSWORD|g" \
      -e "s|@SIP_CALLER_ID@|$SIP_CALLER_ID|g" -e "s|@ASTERISK_ARI_PASSWORD@|$ASTERISK_ARI_PASSWORD|g" "$f" > "$out"
  chmod 600 "$out"
done
for f in /etc/asterisk-templates/*.conf; do cp "$f" /etc/asterisk/; done
exec asterisk -f -U asterisk -G asterisk 2>/dev/null || exec asterisk -f

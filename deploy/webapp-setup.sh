#!/usr/bin/env bash
# Set up Ray's Telegram dashboard (read-only Mini App) on this server. Safe to run again.
#   bash deploy/webapp-setup.sh            choose how to serve it, write the settings into .env, start it
#   bash deploy/webapp-setup.sh --check    only show what it would choose (changes nothing)
# Modes (picked automatically):
#   caddy     ports 80 and 443 free  -> Caddy on 80/443, Let's Encrypt certificate for WEBAPP_HOST   (default)
#   altport   443 taken, 80 free     -> Caddy on 80 + 8443 (certificate via port 80), URL https://HOST:8443/
#   tunnel    80 taken               -> Cloudflare quick tunnel (no account; the URL changes on restart and the
#                                       dashboard re-points the bot's menu button by itself)
# Never touches other projects' containers or ports, and never changes the firewall.
set -euo pipefail
APP=${APP:-/docker/constfix-leads}
HOST=${WEBAPP_HOST:-srv2272028.hstgr.cloud}
CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1
cd "$APP"

port_busy() {      # 0 = some other program (or another project's container) uses TCP port $1
  local p=$1 busy=1
  ss -ltnH "sport = :$p" 2>/dev/null | grep -q . && busy=0
  docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -v '^constfix-leads-caddy-' \
    | grep -Eq "(0\.0\.0\.0|\[::\]|:::):$p->" && return 0
  [ $busy = 1 ] && return 1
  # something listens: is it our own caddy?
  if docker compose ps --status running --services 2>/dev/null | grep -qx caddy; then
    for cp in 80 443; do docker compose port caddy $cp 2>/dev/null | grep -q ":$p\$" && return 1; done
  fi
  return 0
}

MODE=caddy; HTTP_PORT=80; HTTPS_PORT=443; CADDYFILE=Caddyfile; URL="https://$HOST/"; METRICS=""
PROFILES="webapp,webapp-caddy"
if port_busy 80; then
  MODE=tunnel; PROFILES="webapp,webapp-tunnel"; URL=""; METRICS="tunnel:2000"
elif port_busy 443; then
  MODE=altport; CADDYFILE=Caddyfile.altport; HTTPS_PORT=8443
  port_busy 8443 && HTTPS_PORT=8444
  URL="https://$HOST:$HTTPS_PORT/"
fi

echo "== ConstFix dashboard setup =="
echo "ports in use now:"; ss -ltnH 2>/dev/null | awk '{print "   " $4}' | sort -u | head -20
echo "mode: $MODE"
[ -n "$URL" ] && echo "dashboard URL: $URL" || echo "dashboard URL: from the Cloudflare quick tunnel (set automatically)"

# The hostname must point at this server from the outside (on the box itself /etc/hosts may say 127.0.1.1).
PUB=""
if command -v dig >/dev/null; then PUB=$(dig +short "$HOST" @1.1.1.1 | tail -1)
elif command -v host >/dev/null; then PUB=$(host "$HOST" 1.1.1.1 2>/dev/null | awk '/has address/{print $4}' | tail -1)
fi
[ -n "$PUB" ] && echo "public DNS for $HOST: $PUB" || echo "public DNS for $HOST: not checked (no dig/host here)"

if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  case $MODE in
    caddy)   echo "ufw is ON: allow the ports with:  ufw allow 80/tcp && ufw allow 443/tcp";;
    altport) echo "ufw is ON: allow the ports with:  ufw allow 80/tcp && ufw allow $HTTPS_PORT/tcp";;
  esac
else
  echo "ufw: not active (if a Hostinger firewall group is applied in hPanel, ports must be open there too)"
fi

if [ $CHECK = 1 ]; then echo "(--check: nothing changed)"; exit 0; fi

touch .env; chmod 600 .env
set_env() {  # set KEY=VALUE in .env (replace or append)
  local k=$1 v=$2
  if grep -q "^$k=" .env; then sed -i "s|^$k=.*|$k=$v|" .env; else echo "$k=$v" >> .env; fi
}
set_env COMPOSE_PROFILES "$PROFILES"
set_env WEBAPP_HOST "$HOST"
set_env WEBAPP_HTTP_PORT "$HTTP_PORT"
set_env WEBAPP_HTTPS_PORT "$HTTPS_PORT"
set_env WEBAPP_CADDYFILE "$CADDYFILE"
set_env WEBAPP_URL "$URL"
set_env WEBAPP_TUNNEL_METRICS "$METRICS"
echo "saved to .env: COMPOSE_PROFILES=$PROFILES and the WEBAPP_* settings"

if [ "$MODE" != tunnel ]; then docker compose stop tunnel >/dev/null 2>&1 || true; fi
if [ "$MODE" = tunnel ]; then docker compose stop caddy >/dev/null 2>&1 || true; fi
docker compose up -d 2>&1 | tail -6
sleep 15
docker compose ps --format '{{.Name}} | {{.Status}}'
if [ -n "$URL" ]; then
  echo "-- HTTPS check (the first certificate can take up to a minute):"
  for i in 1 2 3 4 5 6; do
    if curl -fsS --max-time 10 "${URL}healthz" >/dev/null 2>&1; then echo "   ${URL}healthz OK"; break; fi
    sleep 10; [ $i = 6 ] && { echo "   not reachable yet. Caddy log:"; docker compose logs --tail 15 caddy | cut -c1-200; }
  done
else
  echo "-- tunnel URL:"; sleep 10
  docker compose exec -T webapp python -c "from leadbot.webapp.server import tunnel_url; print('  ', tunnel_url('tunnel:2000'))"
fi
echo "-- dashboard log:"; docker compose logs --tail 5 webapp | cut -c1-160
echo "Ray: open @ConstFixLeadsBot and tap the 'Dashboard' button next to the message box."

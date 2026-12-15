#!/usr/bin/env bash
# ConstFix Leads: one-time install on the VPS (run as root in the hPanel browser terminal).
#   bash install.sh
# Safe to run again: it only adds what's missing. It never touches other Docker projects.
set -euo pipefail

APP=/opt/constfix-leads
REPO="${REPO:-git@github.com:Constfix/constfix-leads.git}"
KEY=/root/.ssh/constfix_leads_deploy
export GIT_SSH_COMMAND="ssh -i $KEY -o StrictHostKeyChecking=accept-new -o IdentitiesOnly=yes"

mkdir -p /root/.ssh && chmod 700 /root/.ssh
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N "" -f "$KEY" -C "constfix-leads-vps" >/dev/null
fi

if [ ! -d "$APP/.git" ]; then
  if ! git ls-remote "$REPO" >/dev/null 2>&1; then
    echo
    echo "=== One step on GitHub first ==="
    echo "Open the constfix-leads repository > Settings > Deploy keys > Add deploy key."
    echo "Title: VPS. Leave 'Allow write access' OFF. Paste this key:"
    echo
    cat "$KEY.pub"
    echo
    echo "Then run this script again."
    exit 0
  fi
  git clone -q "$REPO" "$APP"
fi

cd "$APP"
git pull -q --ff-only

if [ ! -f .env ]; then
  cp .env.example .env
  CODE="$(shuf -n3 /usr/share/dict/words 2>/dev/null | tr -dc 'a-z\n' | paste -sd- || true)"
  [ -n "$CODE" ] || CODE="$(openssl rand -hex 4)"
  sed -i "s/^TELEGRAM_CLAIM_CODE=.*/TELEGRAM_CLAIM_CODE=$CODE/" .env
fi
chmod 600 .env
mkdir -p data-run && chown 10001:10001 data-run

# Auto-update: every 15 minutes pull new code; rebuild only if it changed.
cat > /etc/cron.d/constfix-leads <<'CRON'
*/15 * * * * root cd /opt/constfix-leads && GIT_SSH_COMMAND="ssh -i /root/.ssh/constfix_leads_deploy -o IdentitiesOnly=yes" bash deploy/update.sh >> /var/log/constfix-leads-update.log 2>&1
CRON

docker compose up -d --build
echo
echo "=== ConstFix Leads is installed (DRY RUN until DRY_RUN=0 in .env) ==="
echo "Next: type your keys into the settings file with:   nano $APP/.env"
echo "Then restart with:                                  cd $APP && docker compose up -d"
echo "In Telegram, send your new bot:  /start $(grep ^TELEGRAM_CLAIM_CODE= .env | cut -d= -f2)"

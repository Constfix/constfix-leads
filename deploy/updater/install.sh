#!/usr/bin/env bash
# One-time install of the ConstFix Leads server updater (run as root on the server, e.g. through the laptop runner).
#   bash deploy/updater/install.sh [owner/repo]
# - makes two SSH deploy keys (read: fetch code + tags; diag: push the 'diag-results' branch only)
# - prints the PUBLIC keys: add them to the repo (read-only for 'read', write for 'diag')
# - installs the updater to /opt/constfix-updater and a systemd timer (every 2 minutes)
# Safe to run again: keeps existing keys, config and state.
set -euo pipefail
REPO="${1:-Constfix/constfix-leads}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ETC=/etc/constfix-updater
KEYS="$ETC/keys"
OPT=/opt/constfix-updater
STATE=/var/lib/constfix-updater

command -v git >/dev/null || { apt-get update -qq && apt-get install -y -qq git; }
command -v python3 >/dev/null || { apt-get update -qq && apt-get install -y -qq python3; }

install -d -m 700 "$ETC" "$KEYS"
install -d -m 755 "$OPT" "$STATE"
for k in read diag; do
  [ -f "$KEYS/$k" ] || ssh-keygen -q -t ed25519 -N "" -C "constfix-updater-$k@$(hostname)" -f "$KEYS/$k"
done
chmod 600 "$KEYS"/read "$KEYS"/diag

# GitHub's SSH host keys, pinned once at install time (compare with GitHub's published fingerprints)
if [ ! -s "$ETC/known_hosts" ]; then
  ssh-keyscan -t ed25519,ecdsa,rsa github.com 2>/dev/null > "$ETC/known_hosts" || true
fi

if [ ! -f "$ETC/config.env" ]; then
  sed "s#^UPDATER_REPO=.*#UPDATER_REPO=$REPO#" "$HERE/config.env.example" > "$ETC/config.env"
  chmod 600 "$ETC/config.env"
fi

install -m 755 "$HERE/updater.py" "$OPT/updater.py"
install -m 644 "$HERE/core.py" "$OPT/core.py"
install -m 644 "$HERE/constfix-updater.service" /etc/systemd/system/constfix-updater.service
install -m 644 "$HERE/constfix-updater.timer" /etc/systemd/system/constfix-updater.timer
systemctl daemon-reload
systemctl enable --now constfix-updater.timer >/dev/null

echo "== updater installed for $REPO (timer every 2 min)"
echo "== PUBLIC deploy keys (add both to github.com/$REPO -> Settings -> Deploy keys):"
echo "-- read (title 'server read', NO write access):"
cat "$KEYS/read.pub"
echo "-- diag (title 'server diag results', WITH write access; only used to push branch diag-results):"
cat "$KEYS/diag.pub"
echo "== repo reachable with the read key?"
if GIT_SSH_COMMAND="ssh -i $KEYS/read -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 -o UserKnownHostsFile=$ETC/known_hosts -o StrictHostKeyChecking=accept-new" \
   git ls-remote "git@github.com:$REPO.git" >/dev/null 2>&1; then
  echo "yes: first fetch now"
  systemctl start constfix-updater.service || true
  journalctl -u constfix-updater.service -n 20 --no-pager | tail -20
else
  echo "not yet: add the keys above, then it starts by itself within 2 minutes"
fi

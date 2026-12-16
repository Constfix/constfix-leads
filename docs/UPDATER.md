# Server updater: deploys and diagnostics without Ray's laptop

The server updates itself from the private repo **Constfix/constfix-leads** (default branch `main`). It runs as a
systemd timer every 2 minutes (`deploy/updater/`, stdlib-only Python on the host). No SSH from a laptop is needed
after the one-time install.

## One-time install (through the laptop runner, while it still works)

```
bash /docker/constfix-leads/deploy/updater/install.sh Constfix/constfix-leads
```

It prints two **public** keys. Add them to the repo (repo-scoped API `POST /repos/Constfix/constfix-leads/keys`, or
Settings → Deploy keys):

| Key | Title | Access | Used for |
|---|---|---|---|
| `/etc/constfix-updater/keys/read` | server read | **read-only** | fetching code, tags and diag requests |
| `/etc/constfix-updater/keys/diag` | server diag results | **write** | pushing branch `diag-results` only |

GitHub deploy keys are per repository and can't be limited to one branch. A write key can push any branch of this
private repo; we accept that. The updater only ever pushes `HEAD:refs/heads/diag-results` with it, and never
fetches code with it.

Within 2 minutes of the keys being added, the updater makes its first fetch. Nothing deploys until a release tag
exists.

Files on the server:

| Path | What |
|---|---|
| `/opt/constfix-updater/{updater.py,core.py}` | the updater (replaced automatically when a release changes them) |
| `/etc/constfix-updater/config.env` | settings (repo, profiles, quiet minutes…) |
| `/etc/constfix-updater/keys/` | the two deploy keys (root only) |
| `/var/lib/constfix-updater/state.json` | deployed / pending / failed tags, history |
| `/var/lib/constfix-updater/snapshots/` | code snapshots for rollback (last 5) |
| `/var/lib/constfix-updater/db-backups/` | DB copy taken before each switch (last 3) |
| `/opt/constfix-leads-src` | bare mirror of the repo (read key) |
| `/opt/constfix-leads-diag` | checkout of `diag-results` (diag key) |

`journalctl -u constfix-updater -n 50` shows what it did.

## Releasing (coordinator)

1. Run the full test suite. Commit and push to `main` (pushing code alone deploys nothing).
2. Make an **annotated** tag named `release-YYYYMMDD-HHMM` (UK time is fine; it only has to sort), with this
   message: the first line is the title for Ray's "What's new", an optional `area: forms` line (forms, leads,
   email, dashboard, safety, spam, replies, reports, server, other), then plain-English text.

   ```
   git tag -a release-20261215-1900 -m "Proof you can read" -m "area: forms" -m "Each form's Proof now opens on a close-up…"
   git push origin main release-20261215-1900
   ```

   A second release in the same minute: `release-20261215-1900-2`. Lightweight (non-annotated) tags are refused.
   Signed tags: set `UPDATER_REQUIRE_SIGNED=1` and put the signing key in `/etc/constfix-updater/allowed_signers`.
3. On its next tick the updater, in order:
   1. Builds `constfix-leads:<tag>` from `git archive <tag>`, with a `VERSION` file of tag + sha.
   2. **Pre-check:** runs the new image with no network against a **copy** of the live database. This covers
      syntax of every module, imports, config, and DB migrations on the copy. A failure marks the tag failed and
      changes nothing live.
   3. **Waits for a quiet window:** no form mid-send (`messages.status='sending'`) and no `assist*`, `regfinish*`
      or `registration_session*` events in the last 15 minutes. That way it never restarts while Ray is solving
      CAPTCHAs or finishing a registration. It publishes "still waiting" once after 2 hours.
   4. Snapshots the code (excluding `data-run/`, `.env` and secrets), copies the database outside `data-run`, and
      tags the running image `:rollback`.
   5. Copies the new code in. `data-run/`, `.env`, `*.env` and `docker-compose.override.yml` are never written.
   6. Runs `docker compose --profile webapp --profile webapp-caddy up -d --no-build`.
   7. **Health check** for 2 minutes. The leadbot container must be running with 0 restarts, a `started` event
      must appear, there must be no Traceback in the leadbot logs (except benign ones, regex
      `UPDATER_BENIGN_TRACE`, default `AssistError`), and the dashboard `/healthz` must answer.
   8. If healthy, it writes the "What's new" entry from the tag message (`deploy/write-changelog.sh`), removes old
      release images, and self-updates the updater files if the release changed them.
   9. If not, it **rolls back automatically** (code snapshot + `:rollback` image + `up -d`), marks the tag failed
      with the reason, and never retries it. Fix the problem and release a **new** tag.
   - DB migrations are not undone by a rollback. They are additive by convention, and a pre-switch DB copy is kept
     in `/var/lib/constfix-updater/db-backups/`.
4. Every result is pushed to branch **`diag-results`**: `status/deploy.json` (current state) and
   `status/history.log` (one line per event: deployed, refused, build failed, precheck failed, rolled back, still
   waiting).

   ```
   git fetch origin diag-results && git show origin/diag-results:status/deploy.json
   ```


### Branch releases (when tags can't be pushed)
The coordinator's git proxy may refuse tag pushes. The updater also treats a branch `release/YYYYMMDD-HHMM[-N]` as
the release `release-YYYYMMDD-HHMM[-N]` (same ordering, never older than the deployed one). Its head commit message
is the release note (first line = title, optional `area:` line, then text):
```
git push origin HEAD:refs/heads/release/20261215-2000
```

## Diagnostics without SSH (coordinator)

Push a file `diag/requests/<id>.sh` to `main`. The id may use letters, digits, `-` and `_`, e.g.
`20261215-1905-forms`. Within 2 minutes the answer appears as `diag/results/<id>.log` on branch `diag-results`
(proof pictures as `diag/results/<id>-shot-<message id>.jpg`). Each id runs once; use a new id to run again.

The file is **not** run by a shell. Each line must be one of these, or the whole request is refused and nothing runs:

```
# comments and blank lines are fine
leadbot tools.forms_rate --hours 3
leadbot forms.proof_audit --days 2
leadbot finder.doctor
leadbot ops smoke --quick
leadbot audit all
leadbot livewatch --minutes 60
leadbot golive_check
leadbot forms.captcha_audit --limit 2000              # read-only (no --apply / --fetch)
leadbot tools.reject_sample --reason pecr --n 25 --hours 6 [--summary] [--count] [--ch --ch-max 150]
leadbot checker.recheck [--refact-all] [--limit N]    # read-only (no --apply)
leadbot checker.email_cleanup                         # read-only (no --apply)
leadbot supply --report                               # form supply, forecast to midnight, what it would fix
leadbot finder.ctlog --report                         # new websites from certificate logs (crt.sh): found / added
leadbot finder.rewatch --report                       # CAPTCHA / no-form firms looked at again after 60 days
leadbot forms.prefilter --report                      # learned form success rates, demoted groups, filtered firms
leadbot finder.source_score --report --days 30          # IMP1: funnel per source (found -> sent -> replies) + weights
leadbot checker.potential --report --top 25            # IMP2d: best leads by job potential + why (read-only)
leadbot tools.dircheck --source rics --pages 1 --profiles 12   # one directory config, live, read-only
leadbot tools.dircheck --source ukala --calls         # XHR/fetch calls behind a JavaScript search ("Next" clicked)
logs leadbot --since 2h --tail 800 --grep assist|captcha     # services: leadbot webapp settings caddy; max 48h
sql: SELECT status, COUNT(*) FROM messages WHERE channel='form' GROUP BY status
shot 143                                              # that form message's proof picture
ps | status | df | uptime | free | version | nproc | stats
```

The full form `docker compose exec -T leadbot python -m leadbot.<module> …` is also accepted.

Rules:
- Only the modules and options above are allowed. Anything with `--apply`, `--db`, paths, shell characters
  (`; | & $ ( ) < > `` ` `` `` \ ``), or any other command is refused.
- `sql:` is one SELECT/WITH statement, run by the updater itself with the database opened **read-only**
  (`mode=ro`, `PRAGMA query_only`). Results are capped at 500 rows and 300 characters per cell.
- All output is redacted before it leaves the server: Telegram tokens, `key/token/secret/password=` values,
  Bearer tokens, API and GitHub tokens, private keys, and app-password-looking strings. It never reads `.env` or
  `data-run/secrets.env`, and no allowed command can.
- At most 3 requests per tick, 10 minutes per command, 2 MB of output per request.

To add a new read-only tool, put its module and options in `core.MODULES` with tests, and release.

## Hostinger fallback

If the updater itself is broken, Hostinger's API still works through the connector:
- `vps_docker_logs` for logs;
- `vps_docker_restart` to restart the project;
- `vps_docker_update`, which only helps once the compose file uses pre-built images (see
  docs/IDEAS_AUTOMATION.md, idea 1).

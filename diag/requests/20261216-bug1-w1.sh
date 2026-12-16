# BUG1 post-release watch #1 (B6 = release-20261216-0625, deployed 02:28 UTC) - read-only
version
sql: SELECT id, ts, type, substr(data,1,280) d FROM events WHERE ts >= '2026-12-16 02:20:00' AND (type LIKE '%fail%' OR type LIKE '%error%' OR type LIKE '%crash%') AND type NOT IN ('form_failed') ORDER BY id
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= '2026-12-16 02:28:00' GROUP BY type ORDER BY n DESC LIMIT 60
leadbot checker.rejudge --report --limit 5000 --examples 20

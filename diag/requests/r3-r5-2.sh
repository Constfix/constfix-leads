# R3 round 4: forms flow check before release 5 (read-only)
sql: SELECT strftime('%H', created_at) AS h, kind, status, COUNT(*) AS n, MAX(substr(created_at,12,5)) AS last FROM messages WHERE channel = 'form' AND created_at >= '2026-12-16 15:00' GROUP BY h, kind, status ORDER BY h
sql: SELECT json_extract(data,'$.reason') AS reason, COUNT(*) AS n, MAX(ts) AS last FROM events WHERE type = 'form_skipped' AND ts >= '2026-12-16 15:30' GROUP BY reason ORDER BY n DESC LIMIT 10
sql: SELECT ts, substr(data,1,300) AS data FROM events WHERE type = 'forms_run' AND ts >= '2026-12-16 15:30' ORDER BY id DESC LIMIT 6
sql: SELECT status, channel, COUNT(*) AS n FROM firms WHERE checked_at >= '2026-12-16 15:30' GROUP BY status, channel ORDER BY n DESC
leadbot supply --report

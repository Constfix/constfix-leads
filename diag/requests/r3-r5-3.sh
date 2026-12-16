# R3 round 4: release 5 (2117, deployed 17:21:51 UTC) first check (read-only)
leadbot finder.claude_search --report
sql: SELECT type, COUNT(*) AS n, MAX(ts) AS last, substr(MAX(data),1,250) AS sample FROM events WHERE type LIKE 'claude_search%' GROUP BY type
sql: SELECT provider, COUNT(*) AS rows, ROUND(SUM(cost_usd),4) AS usd, SUM(units) AS units, MIN(ts) AS first, MAX(ts) AS last FROM spend WHERE ts >= '2026-12-01' AND provider IN ('anthropic_ws','anthropic','anthropic_lines') GROUP BY provider
sql: SELECT status, channel, COUNT(*) AS n FROM firms WHERE source = 'claude_ws' GROUP BY status, channel
sql: SELECT kind, channel, status, COALESCE(personal_line,0) AS pl, COUNT(*) AS n, MAX(substr(created_at,12,5)) AS last FROM messages WHERE created_at >= '2026-12-16 17:21' GROUP BY kind, channel, status, pl
sql: SELECT type, COUNT(*) AS n, MAX(ts) AS last FROM events WHERE ts >= '2026-12-16 17:21' AND (type LIKE 'form%' OR type LIKE 'job_%' OR type LIKE '%error%' OR type LIKE '%pause%' OR type LIKE 'reply%' OR type LIKE 'interested%' OR type LIKE 'rotation%') GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT COUNT(*) AS n FROM firms WHERE status IN ('verified','contacted') AND channel = 'email' AND updated_at >= '2026-12-16 17:21' AND json_valid(form_notes) AND (COALESCE(json_extract(form_notes,'$.no_solicitation'),0) != 0 OR COALESCE(json_extract(form_notes,'$.browser_blocked'),0) != 0 OR COALESCE(json_extract(form_notes,'$.blocked'),0) != 0)
sql: SELECT json_extract(data,'$.to') AS to_channel, json_extract(data,'$.kind') AS kind, COUNT(*) AS n FROM events WHERE type = 'form_filtered' AND ts >= '2026-12-16 17:21' GROUP BY 1, 2
sql: SELECT id, kind, substr(title,1,80) AS title, mode, substr(ts,1,16) AS at FROM app_inbox WHERE ts >= '2026-12-16 17:21' ORDER BY id DESC LIMIT 15
sql: SELECT category, COUNT(*) AS n FROM replies WHERE received_at >= '2026-12-16 17:21' GROUP BY category
leadbot supply --report
logs leadbot --since 15m --tail 400 --grep claude|Claude|web_search|web search|Traceback|ERROR

# R3 round 4: release 5 details (read-only)
sql: SELECT m.id, substr(m.created_at,12,5) AS at, m.variant, m.status, COALESCE(m.personal_line,0) AS pl, f.firm_type, f.source, COALESCE(f.big_blocks,0) AS big_blocks, (SELECT MAX(a.blocks) FROM ch_agents a WHERE a.firm_id = f.id) AS ch_blocks FROM messages m JOIN firms f ON f.id = m.firm_id WHERE m.created_at >= '2026-12-16 17:21' AND m.channel = 'form' ORDER BY m.id
sql: SELECT m.channel, m.kind, COALESCE(m.personal_line,0) AS pl, COUNT(*) AS n, SUM((SELECT MAX(a.blocks) FROM ch_agents a WHERE a.firm_id = m.firm_id) >= 3) AS firms_with_3plus_blocks, SUM(m.variant LIKE 'form-pro%') AS pro_variant FROM messages m WHERE m.status IN ('sent','sent_unconfirmed') AND m.created_at >= '2026-12-15 00:00' GROUP BY m.channel, m.kind, pl
sql: SELECT ts, firm_id, substr(data,1,260) AS data FROM events WHERE type = 'form_rerouted' AND ts >= '2026-12-16 17:21' ORDER BY id
sql: SELECT reject_reason, COUNT(*) AS n FROM firms WHERE source = 'claude_ws' AND status = 'rejected' GROUP BY reject_reason ORDER BY n DESC
sql: SELECT f.firm_type, f.status, f.channel, f.segment FROM firms f WHERE f.source = 'claude_ws' AND f.status IN ('verified','contacted') ORDER BY f.id
sql: SELECT COUNT(*) AS app_rows_today, MAX(ts) AS last FROM app_inbox WHERE ts >= '2026-12-16'

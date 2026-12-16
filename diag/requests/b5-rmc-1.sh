leadbot finder.rmc_self --report
sql: SELECT key, value FROM kv WHERE key LIKE 'rmc_self_lookups:%' ORDER BY key
sql: SELECT result, COUNT(*) FROM rmc_self WHERE done_at >= '2026-12-16 13:52:55' GROUP BY 1 ORDER BY 2 DESC
sql: SELECT office, state, COUNT(*) FROM rmc_self GROUP BY 1, 2 ORDER BY 3 DESC
sql: SELECT COUNT(*), SUM(json_extract(data, '$.looked_up')), SUM(json_extract(data, '$.found')), SUM(json_extract(data, '$.added')), MIN(ts), MAX(ts) FROM events WHERE type = 'rmc_self_run' AND ts >= '2026-12-16 13:52:55'
sql: SELECT f.source, f.status, COALESCE(f.channel, '-'), COUNT(*) FROM firms f WHERE f.source IN ('rmc_self', 'rmc_agent') GROUP BY 1, 2, 3 ORDER BY 4 DESC
sql: SELECT f.source, COUNT(DISTINCT m.firm_id), SUM(m.status = 'sent') FROM messages m JOIN firms f ON f.id = m.firm_id WHERE f.source IN ('rmc_self', 'rmc_agent') GROUP BY 1
sql: SELECT f.id, f.name, f.domain, f.status, f.channel, f.reject_reason FROM firms f WHERE f.source = 'rmc_self' ORDER BY f.id DESC LIMIT 15
sql: SELECT ts, substr(data, 1, 300) FROM events WHERE type = 'rmc_self_run' ORDER BY id DESC LIMIT 6

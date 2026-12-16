sql: SELECT key, value FROM kv WHERE key IN ('job_last:recheck')
sql: SELECT value, COUNT(*) n FROM kv WHERE key LIKE 'sic_only:%' GROUP BY value
sql: SELECT COUNT(*) n, MIN(ts), MAX(ts) FROM events WHERE type='sic_only_recheck'
sql: SELECT json_extract(data,'$.channel') ch, substr(json_extract(data,'$.reason'),1,70) r, COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE type='send_gate' AND ts >= '2026-12-16 16:38:00' AND json_extract(data,'$.ok')=0 GROUP BY ch, r ORDER BY n DESC LIMIT 15

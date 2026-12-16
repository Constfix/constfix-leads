# BUG1 post-release watch: form throughput after B6 (runs of 1?) - read-only
sql: SELECT ts, substr(data,250,400) tail FROM events WHERE type='forms_run' AND ts >= '2026-12-16 01:40:00' ORDER BY id
sql: SELECT COUNT(*) n, SUM(score IS NOT NULL) scored FROM firms f WHERE status='verified' AND channel='form' AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status IN ('sent','sending'))
sql: SELECT substr(ts,1,13) hr, type, COUNT(*) n FROM events WHERE type IN ('verified','rejected','form_sent','form_failed','form_sent_unconfirmed','form_skipped','forms_run') AND ts >= '2026-12-15 22:00' GROUP BY hr, type ORDER BY hr, type
sql: SELECT key, substr(value,1,120) v FROM kv WHERE key LIKE 'forms_%' OR key LIKE 'pace%' OR key LIKE '%paused%' OR key LIKE 'requeue_fixed%' ORDER BY key LIMIT 40
leadbot tools.forms_rate --hours 4

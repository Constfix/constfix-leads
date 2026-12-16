# BUG1 supply: has the Companies House source weight been lowered (source health / brain) while it was failing? (read-only)
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='tunable_change' AND (data LIKE '%companies_house%' OR data LIKE '%"sources"%') AND ts >= '2026-12-14' ORDER BY id
sql: SELECT ts, source, substr(data,1,300) d FROM events WHERE (type LIKE '%backoff%' OR type LIKE '%back_off%' OR type LIKE 'source_health%' OR type LIKE 'quota%') AND ts >= '2026-12-15 12:00' ORDER BY id DESC LIMIT 20
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key LIKE 'quota:%' OR key LIKE 'health%' OR key LIKE 'source_runs:%' ORDER BY key DESC LIMIT 20

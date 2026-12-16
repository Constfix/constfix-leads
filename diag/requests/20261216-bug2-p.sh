sql: SELECT id, firm_id, substr(ts,1,16) AS at, type, substr(data,1,600) AS data FROM events WHERE firm_id IN (1915, 1723, 2003, 1223, 3383) AND (data LIKE '%fill honestly%' OR type IN ('form_field_blockers','form_skipped')) ORDER BY id DESC LIMIT 30
sql: SELECT id, firm_id, substr(ts,1,16) AS at, type, substr(data,1,500) AS data FROM events WHERE id IN (2688, 3386, 3515)
sql: SELECT id, domain, status, channel, form_url FROM firms WHERE id IN (2688, 3386, 3515)
sql: SELECT key, value FROM kv WHERE key LIKE 'check_retry:%' AND (key LIKE '%2688' OR key LIKE '%3386' OR key LIKE '%3515' OR key LIKE '%1915' OR key LIKE '%1723' OR key LIKE '%2003' OR key LIKE '%1223' OR key LIKE '%3383')
sql: SELECT firm_id, substr(ts,1,16) AS at, type, substr(data,1,300) AS data FROM events WHERE type='form_skipped' AND data LIKE '%fill honestly%' AND ts >= '2026-12-15 00:00' ORDER BY id DESC LIMIT 25
sql: SELECT id, substr(json_extract(form_notes,'$.fields'),1400,1600) AS fields_rest FROM firms WHERE id IN (1915, 1723, 2003, 1223)

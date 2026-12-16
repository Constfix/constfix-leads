sql: SELECT f.id, j.value FROM firms f, json_each(json_extract(f.form_notes,'$.fields')) j WHERE f.id IN (1915, 1723, 2003, 1223, 2688, 3386, 3515)
sql: SELECT id, json_extract(form_notes,'$.auto_answers') AS auto, json_extract(form_notes,'$.captcha_signals') AS cap, json_extract(form_notes,'$.widget') AS widget FROM firms WHERE id IN (1915, 1723, 2003, 1223, 2688, 3386, 3515, 3383)
sql: SELECT id, firm_id, substr(ts,1,16) AS at, type, substr(data,1,380) AS d1 FROM events WHERE firm_id IN (2688, 3386, 3515) AND type LIKE 'form%' ORDER BY id DESC LIMIT 15
sql: SELECT id, firm_id, type, substr(data,380,380) AS d2, substr(data,760,380) AS d3, substr(data,1140,380) AS d4 FROM events WHERE firm_id IN (1915, 2003, 1723, 1223) AND type='form_failed' AND ts >= '2026-12-16'
sql: SELECT id, firm_id, type, substr(data,1520,380) AS d5, substr(data,1900,380) AS d6, substr(data,2280,380) AS d7 FROM events WHERE firm_id IN (1915, 2003, 1723, 1223) AND type='form_failed' AND ts >= '2026-12-16'
sql: SELECT key, value FROM kv WHERE key LIKE '%retry%' AND (value LIKE '%2688%' OR value LIKE '%3386%' OR value LIKE '%3515%' OR key LIKE '%2688%' OR key LIKE '%3386%' OR key LIKE '%3515%') LIMIT 10

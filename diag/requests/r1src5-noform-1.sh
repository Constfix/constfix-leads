sql: SELECT status, channel, json_extract(form_notes, '$.reason') AS r, count(*) FROM firms WHERE status IN ('verified', 'contacted') AND channel IN ('email', 'none') GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 25
sql: SELECT channel, json_extract(form_notes, '$.signals.human_check') AS hc, count(*) FROM firms WHERE status IN ('verified', 'contacted') AND channel IN ('email', 'none') GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 25
sql: SELECT json_extract(form_notes, '$.form_problem') AS p, count(*) FROM firms WHERE status IN ('verified', 'contacted') AND channel = 'none' GROUP BY 1 ORDER BY 2 DESC LIMIT 20
sql: SELECT channel, substr(form_notes, 1, 400) FROM firms WHERE status = 'verified' AND channel IN ('email', 'none') ORDER BY random() LIMIT 6
sql: SELECT json_extract(data, '$.reason') AS r, count(*) FROM events WHERE type = 'form_skipped' AND ts >= datetime('now', '-48 hours') GROUP BY 1 ORDER BY 2 DESC LIMIT 20
sql: SELECT json_extract(data, '$.reason') AS r, count(*) FROM events WHERE type = 'form_failed' AND ts >= datetime('now', '-48 hours') GROUP BY 1 ORDER BY 2 DESC LIMIT 20
sql: SELECT substr(data, 1, 300) FROM events WHERE type IN ('form_skipped', 'form_failed') ORDER BY id DESC LIMIT 4
sql: SELECT reject_reason, count(*) FROM firms WHERE status = 'rejected' AND reject_reason LIKE 'no usable form%' GROUP BY 1 ORDER BY 2 DESC LIMIT 15
sql: SELECT json_extract(form_notes, '$.signals.tool') AS tool, json_extract(form_notes, '$.signals.builder') AS b, count(*) FROM firms WHERE status IN ('verified', 'contacted') AND channel IN ('email', 'none') GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20
sql: SELECT count(*), sum(form_notes IS NULL), sum(json_extract(form_notes, '$.captcha') IS NOT NULL) FROM firms WHERE status IN ('verified', 'contacted') AND channel IN ('email', 'none')

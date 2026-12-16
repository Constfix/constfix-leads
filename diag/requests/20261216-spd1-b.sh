# SPEED1: container memory history (nightly ops check) + per-firm time for skipped firms (read-only)
sql: SELECT ts, data FROM events WHERE type='ops_procs' ORDER BY id DESC LIMIT 6
sql: SELECT ts, type, data FROM events WHERE type IN ('forms_browser_error','form_error') AND ts > datetime('now','-48 hours') AND (data LIKE '%memory%' OR data LIKE '%crash%' OR data LIKE '%Target%closed%' OR data LIKE '%time limit%') ORDER BY id DESC LIMIT 12
sql: SELECT json_extract(data,'$.error') e, COUNT(*) n FROM events WHERE type='form_error' AND ts > datetime('now','-48 hours') GROUP BY substr(e,1,40) ORDER BY n DESC LIMIT 12
sql: SELECT substr(json_extract(data,'$.reason'),1,40) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts > datetime('now','-24 hours') GROUP BY r ORDER BY n DESC LIMIT 15
sql: SELECT COUNT(*) n, SUM(json_extract(data,'$.secs')) s FROM events WHERE type='form_sent' AND ts > datetime('now','-48 hours') AND json_extract(data,'$.dwell') > json_extract(data,'$.secs')
sql: SELECT ROUND(AVG(json_extract(data,'$.dwell') - json_extract(data,'$.secs')),1) extra, COUNT(*) n FROM events WHERE type IN ('form_sent','form_failed','form_sent_unconfirmed') AND ts > datetime('now','-48 hours')
sql: SELECT substr(ts,1,16) t, json_extract(data,'$.worker') w, json_extract(data,'$.attempted') a, json_extract(data,'$.secs') s, json_extract(data,'$.pacing_secs') p, json_extract(data,'$.avg_form_secs') f, json_extract(data,'$.note') note FROM events WHERE type='forms_run' AND ts > datetime('now','-12 hours') ORDER BY id DESC LIMIT 25
sql: SELECT key, value FROM kv WHERE key LIKE 'forms_last_submit_ts%' OR key LIKE 'job_last:forms%'

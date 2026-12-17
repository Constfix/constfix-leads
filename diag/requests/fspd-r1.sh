# FORMS-SPEED r1: last 3 days of form attempts - outcome classes, skip reasons, timings
sql: SELECT date(created_at) d, status, COALESCE(proof_level,'-') p, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-3 days') GROUP BY 1,2,3 ORDER BY 1,4 DESC
sql: SELECT type, COUNT(*) n FROM events WHERE type LIKE 'form%' AND ts >= datetime('now','-3 days') GROUP BY 1 ORDER BY 2 DESC
sql: SELECT substr(json_extract(data,'$.reason'),1,64) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts >= datetime('now','-3 days') GROUP BY 1 ORDER BY n DESC LIMIT 70
sql: SELECT substr(json_extract(data,'$.detail'),1,70) r, COUNT(*) n FROM events WHERE type='form_failed' AND ts >= datetime('now','-3 days') GROUP BY 1 ORDER BY n DESC LIMIT 60
sql: SELECT substr(json_extract(data,'$.detail'),1,70) r, COUNT(*) n FROM events WHERE type='form_sent_unconfirmed' AND ts >= datetime('now','-3 days') GROUP BY 1 ORDER BY n DESC LIMIT 40
sql: SELECT substr(json_extract(data,'$.error'),1,70) r, COUNT(*) n FROM events WHERE type='form_error' AND ts >= datetime('now','-3 days') GROUP BY 1 ORDER BY n DESC LIMIT 25
sql: SELECT substr(blocked_reason,1,70) r, status, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-3 days') AND status NOT IN ('sent') GROUP BY 1,2 ORDER BY n DESC LIMIT 50
sql: SELECT type, COUNT(*) n, ROUND(AVG(json_extract(data,'$.steps.total')),1) total, ROUND(AVG(json_extract(data,'$.steps.pace')),1) pace, ROUND(AVG(json_extract(data,'$.steps.load')),1) load, ROUND(AVG(json_extract(data,'$.steps.fill')),1) fill, ROUND(AVG(json_extract(data,'$.steps.wait')),1) wait, ROUND(AVG(json_extract(data,'$.steps.prep')),1) prep, ROUND(AVG(json_extract(data,'$.steps.confirm')),1) confirm, ROUND(AVG(json_extract(data,'$.steps.after')),1) after FROM events WHERE type IN ('form_sent','form_sent_unconfirmed','form_failed','form_dry_run') AND ts >= datetime('now','-3 days') GROUP BY 1
sql: WITH t AS (SELECT CAST(json_extract(data,'$.steps.total') AS REAL) v FROM events WHERE type IN ('form_sent','form_sent_unconfirmed','form_failed') AND ts >= datetime('now','-3 days') AND json_extract(data,'$.steps.total') IS NOT NULL) SELECT (SELECT COUNT(*) FROM t) n, (SELECT v FROM t ORDER BY v LIMIT 1 OFFSET (SELECT COUNT(*)/2 FROM t)) p50, (SELECT v FROM t ORDER BY v LIMIT 1 OFFSET (SELECT COUNT(*)*9/10 FROM t)) p90, (SELECT MAX(v) FROM t) mx
leadbot tools.forms_rate --hours 24
leadbot forms.retry_gate --report
leadbot forms.firewall_report --days 3
nproc
stats

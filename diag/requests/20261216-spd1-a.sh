# SPEED1: live per-form timings + server headroom (read-only)
free
uptime
ps
sql: SELECT key, value, updated_at, by FROM app_settings WHERE key LIKE 'forms%' OR key LIKE 'pause%'
sql: SELECT e.type, COUNT(*) n, ROUND(AVG(json_extract(e.data,'$.secs')),1) secs, ROUND(AVG(json_extract(e.data,'$.dwell')),1) dwell, ROUND(AVG((julianday(e.ts)-julianday(m.created_at))*86400),1) written_to_end, MIN(e.ts) first, MAX(e.ts) last FROM events e LEFT JOIN messages m ON m.id=json_extract(e.data,'$.message_id') WHERE e.type IN ('form_sent','form_failed','form_sent_unconfirmed') AND e.ts > datetime('now','-24 hours') GROUP BY e.type
sql: SELECT CAST(json_extract(data,'$.secs')/10 AS INT)*10 bucket, COUNT(*) n FROM events WHERE type IN ('form_sent','form_failed','form_sent_unconfirmed') AND ts > datetime('now','-48 hours') GROUP BY bucket ORDER BY bucket
sql: SELECT substr(json_extract(data,'$.detail'),1,28) d, type, COUNT(*) n, ROUND(AVG(json_extract(data,'$.secs')),1) secs, ROUND(AVG(json_extract(data,'$.dwell')),1) dwell FROM events WHERE type IN ('form_sent','form_failed','form_sent_unconfirmed') AND ts > datetime('now','-48 hours') GROUP BY d, type HAVING n >= 3 ORDER BY n DESC LIMIT 30
sql: SELECT json_extract(data,'$.worker') w, COUNT(*) runs, SUM(json_extract(data,'$.attempted')) tried, SUM(json_extract(data,'$.sent')+json_extract(data,'$.sent_unconfirmed')+json_extract(data,'$.failed')) clicked, ROUND(SUM(json_extract(data,'$.secs'))) wall, ROUND(SUM(json_extract(data,'$.pacing_secs'))) pacing, ROUND(AVG(json_extract(data,'$.avg_form_secs')),1) avg_form, MAX(json_extract(data,'$.max_form_secs')) max_form, SUM(json_extract(data,'$.browser_launches')) launches FROM events WHERE type='forms_run' AND ts > datetime('now','-48 hours') GROUP BY w
sql: SELECT substr(ts,1,13) hr, json_extract(data,'$.worker') w, COUNT(*) runs, SUM(json_extract(data,'$.attempted')) tried, SUM(json_extract(data,'$.sent')+json_extract(data,'$.sent_unconfirmed')+json_extract(data,'$.failed')) clicked, ROUND(SUM(json_extract(data,'$.secs'))) wall, ROUND(SUM(json_extract(data,'$.pacing_secs'))) pacing FROM events WHERE type='forms_run' AND ts > datetime('now','-30 hours') GROUP BY hr, w ORDER BY hr DESC LIMIT 40
sql: SELECT type, COUNT(*) n FROM events WHERE source='forms' AND ts > datetime('now','-24 hours') GROUP BY type ORDER BY n DESC LIMIT 30
sql: SELECT COUNT(*) n, ROUND(AVG(json_extract(data,'$.secs')),1) secs FROM events WHERE type='form_dry_run' AND ts > datetime('now','-48 hours')
leadbot tools.forms_rate --hours 24

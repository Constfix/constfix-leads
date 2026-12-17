status
stats
leadbot supply --report
leadbot supply --watch
leadbot tools.forms_rate --hours 72
sql: SELECT key, value FROM kv WHERE key IN ('forms_paused','forms_cap_halved_on','paused','supply_last','supply_boost') OR key LIKE 'setting%' OR key LIKE 'app_setting%' OR key LIKE 'settings:%'
sql: SELECT substr(COALESCE(clicked_at,sent_at),1,10) d, status, COALESCE(proof_level,'-') pl, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(variant,'') NOT IN ('assist','by_hand') AND COALESCE(clicked_at,sent_at) >= '2026-12-14' GROUP BY 1,2,3 ORDER BY 1,4 DESC
sql: SELECT substr(ts,1,13) h, COUNT(*) runs, ROUND(SUM(json_extract(data,'$.secs'))) secs, SUM(json_extract(data,'$.attempted')) att, SUM(json_extract(data,'$.sent')) sent, SUM(json_extract(data,'$.sent_unconfirmed')) unc, SUM(json_extract(data,'$.failed')) failed, ROUND(SUM(json_extract(data,'$.held_secs'))) held, SUM(json_extract(data,'$.claimed_elsewhere')) clm FROM events WHERE type='forms_run' AND ts >= datetime('now','-30 hours') GROUP BY 1 ORDER BY 1
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= '2026-12-17' AND (type LIKE 'form%' OR type LIKE '%forms%' OR type LIKE 'lane%' OR type LIKE '%crash%' OR type LIKE '%error%' OR type LIKE 'release%' OR type LIKE 'startup%' OR type LIKE 'load%') GROUP BY type ORDER BY n DESC LIMIT 60
sql: SELECT status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms GROUP BY 1,2 ORDER BY n DESC LIMIT 40
logs leadbot --since 8h --tail 300 --grep Traceback|forms lane|forms worker|forms_run|Exception|crash|holding back

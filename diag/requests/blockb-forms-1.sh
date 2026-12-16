sql: SELECT key, value, updated_at FROM app_settings ORDER BY key
sql: SELECT key, value FROM kv WHERE key IN ('forms_paused','forms_cap_halved_on','paused','emails_paused') OR key LIKE 'job_last:forms%' ORDER BY key
sql: SELECT COUNT(*) clicks FROM messages WHERE channel='form' AND status IN ('sent','failed','sending') AND COALESCE(variant,'') NOT IN ('assist','by_hand') AND ((clicked_at >= '2026-12-16 00:00:00') OR (clicked_at IS NULL AND sent_at >= '2026-12-16 00:00:00'))
sql: SELECT status, COALESCE(proof_level,'-') pl, kind, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(clicked_at, sent_at, created_at) >= '2026-12-16 00:00:00' GROUP BY status, pl, kind ORDER BY n DESC
sql: SELECT substr(COALESCE(clicked_at, sent_at, created_at),1,15) t10, kind, status, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(clicked_at, sent_at, created_at) >= '2026-12-16 14:30:00' GROUP BY t10, kind, status ORDER BY t10
sql: SELECT id, ts, substr(data,1,350) d FROM events WHERE type='forms_run' ORDER BY id DESC LIMIT 6
sql: SELECT type, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE ts >= '2026-12-16 15:00:00' AND (type LIKE 'forms%' OR type LIKE 'job%' OR type LIKE '%retry%' OR type LIKE '%park%' OR type LIKE '%wix%' OR type LIKE '%requeue%' OR type LIKE 'form_%') GROUP BY type ORDER BY n DESC
sql: SELECT json_extract(data,'$.kind') k, json_extract(data,'$.ok') ok, substr(json_extract(data,'$.reason'),1,80) r, COUNT(*) n FROM events WHERE type='send_gate' AND ts >= '2026-12-16 15:20:00' AND json_extract(data,'$.channel')='form' GROUP BY k, ok, r ORDER BY n DESC LIMIT 40
sql: SELECT ts, substr(data,1,400) d FROM events WHERE type='job_failed' AND ts >= '2026-12-16 15:00:00' ORDER BY id DESC LIMIT 8
logs leadbot --since 75m --tail 400 --grep forms|Traceback|Error|ceiling|cap reached
leadbot supply --report

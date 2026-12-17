leadbot finder.doctor
leadbot finder.source_score --report --days 3
sql: SELECT substr(created_at,1,10) d, CASE WHEN instr(source,':')>0 THEN substr(source,1,instr(source,':')-1) ELSE source END s, COUNT(*) n FROM firms WHERE created_at >= '2026-12-13' GROUP BY 1,2 ORDER BY 1,3 DESC
sql: SELECT substr(checked_at,1,10) d, status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms WHERE checked_at >= '2026-12-14' GROUP BY 1,2,3 ORDER BY 1,4 DESC
sql: SELECT substr(reject_reason,1,70) r, COUNT(*) n FROM firms WHERE status='rejected' AND checked_at >= '2026-12-15' GROUP BY 1 ORDER BY 2 DESC LIMIT 30
sql: SELECT status, channel, form_url IS NOT NULL has_form, CASE WHEN json_valid(form_notes) THEN COALESCE(json_extract(form_notes,'$.captcha'),0) ELSE 'x' END cap, CASE WHEN json_valid(form_notes) THEN COALESCE(json_extract(form_notes,'$.tickbox'),0) ELSE 'x' END tick, is_corporate corp, COUNT(*) n FROM firms WHERE status IN ('verified','contacted','replied') GROUP BY 1,2,3,4,5,6 ORDER BY n DESC LIMIT 40
sql: SELECT d, COUNT(*) n FROM (SELECT f.id, MAX(substr(m.sent_at,1,10)) d FROM firms f JOIN messages m ON m.firm_id=f.id AND m.channel='form' AND m.status='sent' WHERE f.status IN ('verified','contacted') GROUP BY f.id) GROUP BY d ORDER BY d
sql: SELECT substr(source,1,30) s, MIN(contacted_on) lo, MAX(contacted_on) hi, SUM(replied) rep, COUNT(*) n FROM contact_history GROUP BY 1 ORDER BY n DESC LIMIT 20
sql: SELECT COUNT(*) parked FROM kv WHERE key LIKE 'form_parked:%' AND value LIKE '{%'
sql: SELECT COUNT(*) deferred FROM kv WHERE key LIKE 'rot_defer:%' AND value > '2026-12-17'
sql: SELECT (SELECT COUNT(*) FROM kv k WHERE k.key='form_try:'||f.id AND k.value='2026-12-17') tried_today, EXISTS(SELECT 1 FROM kv pk WHERE pk.key='form_parked:'||f.id AND pk.value LIKE '{%') parked, EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status='sent') sent_before, EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain) hist, COUNT(*) n FROM firms f WHERE f.status='verified' AND f.channel='form' GROUP BY 1,2,3,4
sql: SELECT substr(CASE WHEN json_valid(form_notes) THEN COALESCE(json_extract(form_notes,'$.why'), json_extract(form_notes,'$.reason'), json_extract(form_notes,'$.status'), substr(form_notes,1,50)) ELSE substr(form_notes,1,50) END,1,60) why, COUNT(*) n FROM firms WHERE status='verified' AND channel='none' GROUP BY 1 ORDER BY 2 DESC LIMIT 25
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= datetime('now','-6 hours') GROUP BY type ORDER BY n DESC LIMIT 45
logs leadbot --since 3h --tail 150 --grep finder|discover|quota|budget|429|resting|plan|source

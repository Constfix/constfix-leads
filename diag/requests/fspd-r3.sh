# FORMS-SPEED r3: outcomes since the 17 Dec forms fixes, proof pictures of 'not sure', outlines of 'unchanged'
sql: SELECT status, COALESCE(proof_level,'-') p, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= '2026-12-17 02:30:00' GROUP BY 1,2 ORDER BY 3 DESC
sql: SELECT id, substr(mailbox,1,60) url, status, COALESCE(proof_level,'-') p, substr(blocked_reason,1,150) r FROM messages WHERE channel='form' AND created_at >= '2026-12-17 02:30:00' AND NOT (status='sent' AND proof_level IN ('page','server','email')) ORDER BY id
sql: SELECT date(m.created_at) d, COUNT(*) n FROM messages m WHERE m.channel='form' AND m.created_at >= datetime('now','-3 days') AND m.blocked_reason LIKE '%confirm you%human%' GROUP BY 1
sql: SELECT substr(json_extract(data,'$.error'),1,40) e, json_extract(data,'$.after_click') ac, COUNT(*) n FROM events WHERE type='form_error' AND ts >= datetime('now','-3 days') GROUP BY 1,2 ORDER BY n DESC LIMIT 10
sql: SELECT e.firm_id, e.ts, substr(f.website,1,50) site, substr(json_extract(e.data,'$.reason'),1,60) r FROM events e LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type='form_skipped' AND e.ts >= datetime('now','-3 days') AND json_extract(e.data,'$.reason') LIKE 'time limit%' ORDER BY e.ts LIMIT 30
shot 824
shot 1093
shot 1097
shot 914
shot 871
shot 1069
shot 985
leadbot forms.outline --message 1038
leadbot forms.outline --message 1064
leadbot forms.outline --message 1032

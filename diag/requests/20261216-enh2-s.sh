version
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='rejudge' ORDER BY id DESC LIMIT 3
sql: SELECT e.ts, e.firm_id, substr(f.name,1,34) name, f.domain, json_extract(e.data,'$.rule') rule, json_extract(e.data,'$.version') v, substr(json_extract(e.data,'$.reason'),1,60) reason FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='rejected' AND e.source='rejudge' AND e.ts >= '2026-12-16 07:00' ORDER BY e.id
sql: SELECT id, substr(name,1,30) name, status, channel, substr(reject_reason,1,50) rr FROM firms WHERE domain IN ('thepropertyai.co.uk','kingshillmanagement.com','hrinternational.co.uk','standard.co.uk')
sql: SELECT COUNT(*) n, MIN(value) first, MAX(value) last FROM kv WHERE key LIKE 'rejudge:2:%'
sql: SELECT substr(json_extract(data,'$.why'),1,60) why, COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE type='email_held' GROUP BY 1 ORDER BY n DESC
sql: SELECT e.firm_id, substr(f.name,1,30) name, ROUND(COALESCE(f.potential,0.5),2) pot, json_extract(e.data,'$.to') addr, substr(json_extract(e.data,'$.why'),1,60) why FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='email_held' ORDER BY f.potential DESC LIMIT 30
sql: SELECT m.id, substr(m.sent_at,12,5) t, m.status, substr(f.name,1,30) name, c.email FROM messages m JOIN firms f ON f.id=m.firm_id LEFT JOIN contacts c ON c.id=m.contact_id WHERE m.channel='email' AND m.created_at >= date('now') ORDER BY m.id

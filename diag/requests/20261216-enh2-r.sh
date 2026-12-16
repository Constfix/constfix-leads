version
sql: SELECT ts, json_extract(data,'$.repairpage') rp, json_extract(data,'$.cache') cache FROM events WHERE type='portal_users' ORDER BY id DESC LIMIT 8
sql: SELECT COUNT(*) n FROM kv WHERE key LIKE 'portal_rp:%'
sql: SELECT e.ts, e.firm_id, substr(f.name,1,34) name, f.domain, json_extract(e.data,'$.portal') portal, substr(json_extract(e.data,'$.url'),1,60) url, f.status, f.channel FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='portal_tagged' ORDER BY e.id
sql: SELECT p.portal, p.how, COUNT(*) n FROM firm_portals p GROUP BY 1,2 ORDER BY n DESC
sql: SELECT ts, firm_id, substr(data,1,150) d FROM events WHERE type IN ('portal_user_to_email','portal_user_no_address') AND ts >= '2026-12-16 03:52' ORDER BY id
sql: SELECT substr(json_extract(data,'$.why'),1,60) why, COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE type='email_held' GROUP BY 1 ORDER BY n DESC
sql: SELECT e.firm_id, substr(f.name,1,30) name, f.domain, ROUND(COALESCE(f.potential,0.5),2) pot, json_extract(e.data,'$.to') addr, substr(json_extract(e.data,'$.why'),1,60) why FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='email_held' ORDER BY f.potential DESC LIMIT 40
sql: SELECT substr(created_at,12,5) t, status, COUNT(*) n FROM messages WHERE channel='email' AND created_at >= date('now') GROUP BY 1,2 ORDER BY 1 LIMIT 60
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='rejudge' ORDER BY id DESC LIMIT 3
sql: SELECT e.ts, e.firm_id, substr(f.name,1,34) name, f.domain, json_extract(e.data,'$.rule') rule, json_extract(e.data,'$.version') v, substr(json_extract(e.data,'$.reason'),1,60) reason FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='rejected' AND e.source='rejudge' AND e.ts >= '2026-12-16 07:00' ORDER BY e.id
sql: SELECT id, substr(name,1,30) name, status, channel, substr(reject_reason,1,50) rr FROM firms WHERE domain IN ('thepropertyai.co.uk','kingshillmanagement.com','hrinternational.co.uk','standard.co.uk')

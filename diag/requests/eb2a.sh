sql: SELECT substr(json_extract(data,'$.error'),1,110) r, COUNT(*) n FROM events WHERE type='form_error' AND ts >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 40
sql: SELECT substr(json_extract(data,'$.detail'),1,110) r, COUNT(*) n FROM events WHERE type='form_failed' AND ts >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 40
sql: SELECT substr(json_extract(data,'$.reason'),1,110) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 50
sql: SELECT type, COUNT(*) n FROM events WHERE type LIKE 'form%' AND ts >= datetime('now','-3 days') GROUP BY type ORDER BY n DESC
sql: SELECT e.ts, e.type, e.firm_id, substr(e.data,1,400) FROM events e WHERE e.firm_id=748 AND e.type LIKE 'form%' ORDER BY e.id DESC LIMIT 12
sql: SELECT f.id, f.domain, f.status, f.channel, substr(f.form_url,1,90) u FROM firms f WHERE f.domain LIKE '%claughtons%' OR f.domain LIKE '%huntpropertyservices%'
sql: SELECT e.ts, e.firm_id, substr(e.data,1,500) FROM events e JOIN firms f ON f.id=e.firm_id WHERE (f.domain LIKE '%claughtons%' OR f.domain LIKE '%huntpropertyservices%') AND e.type LIKE 'form%' ORDER BY e.id DESC LIMIT 12

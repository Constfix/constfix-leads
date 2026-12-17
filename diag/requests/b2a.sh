sql: SELECT substr(blocked_reason,1,100) r, COUNT(*) n FROM messages WHERE channel='form' AND status='failed' AND created_at >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 45
sql: SELECT substr(json_extract(data,'$.reason'),1,90) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 45
sql: SELECT m.id, m.firm_id, f.domain, m.status, m.created_at, substr(m.blocked_reason,1,200) FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.firm_id=748 OR (m.channel='form' AND m.blocked_reason LIKE '%could not be ticked%' AND m.created_at >= datetime('now','-3 days')) ORDER BY m.id DESC LIMIT 30
sql: SELECT f.id, f.domain, f.status, f.channel, substr(f.form_url,1,80) FROM firms f WHERE f.domain IN ('claughtons.net','huntpropertyservices.co.uk')
forms.firewall_report --days 3

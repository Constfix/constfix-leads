# why forms failed today (Ray 23:51 "check the reasonings and have fixes")
version
status
leadbot forms.proof_audit --days 1
sql: SELECT m.id, substr(m.created_at,12,5) t, m.status, substr(COALESCE(m.blocked_reason,''),1,140) reason, f.domain, f.form_url FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at >= date('now') AND m.status IN ('failed','blocked') ORDER BY m.id DESC LIMIT 80
sql: SELECT substr(COALESCE(blocked_reason,''),1,70) reason, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= date('now') AND status IN ('failed','blocked') GROUP BY reason ORDER BY n DESC LIMIT 40

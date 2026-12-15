# IMP2d: firm kinds + tracked sends + replies, for the 'replies by kind of firm' funnel and the send-time analysis
sql: SELECT segment, firm_type, COUNT(*) n FROM firms WHERE status IN ('verified','contacted','replied') GROUP BY segment, firm_type ORDER BY n DESC LIMIT 70
sql: SELECT COUNT(*) form_rows, SUM(status='sent') sent, SUM(track_state='accepted') accepted, SUM(track_state IS NOT NULL) tracked, MIN(created_at) first, MAX(created_at) last FROM messages WHERE channel='form'
sql: SELECT r.category, COUNT(*) n, COUNT(DISTINCT r.firm_id) firms FROM replies r GROUP BY r.category ORDER BY n DESC
sql: SELECT f.segment, f.firm_type, r.category, substr(r.received_at,1,16) t, f.name FROM replies r JOIN firms f ON f.id=r.firm_id WHERE r.category NOT IN ('bounce','newsletter') ORDER BY r.id DESC LIMIT 40

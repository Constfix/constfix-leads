# R3 round 2d: 7-day rotation wave watch (read-only)
sql: SELECT m.kind, m.status, COUNT(*) AS n, SUM(COALESCE(m.proof_level,'') IN ('email','server','page')) AS proved, MAX(substr(m.created_at,1,16)) AS last FROM messages m WHERE m.channel = 'form' AND m.created_at >= '2026-12-16 15:20' GROUP BY m.kind, m.status
sql: SELECT r.id, r.category, m.kind, substr(m.sent_at,1,16) AS sent, substr(r.received_at,1,16) AS at FROM replies r LEFT JOIN messages m ON m.id = r.message_id WHERE r.received_at >= '2026-12-16 15:20' ORDER BY r.id
sql: SELECT type, COUNT(*) AS n FROM events WHERE ts >= '2026-12-16 15:20' AND (type LIKE '%opt_out%' OR type LIKE '%complain%' OR type LIKE '%dnc%' OR type LIKE 'reply%' OR type LIKE '%brake%') GROUP BY type

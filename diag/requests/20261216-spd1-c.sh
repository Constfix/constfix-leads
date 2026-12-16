# SPEED1: caps today + accept share (read-only)
sql: SELECT date(sent_at) d, SUM(status IN ('sent','failed','sending')) attempts, SUM(status='sending' OR (status='sent' AND COALESCE(blocked_reason,'') NOT LIKE 'sent_unconfirmed%' AND COALESCE(proof_level,'') NOT IN ('unconfirmed','failed'))) accepted FROM messages WHERE channel='form' AND COALESCE(variant,'') NOT IN ('assist','by_hand') AND sent_at >= date('now','-4 days') GROUP BY d ORDER BY d
sql: SELECT json_extract(data,'$.note') note, COUNT(*) n FROM events WHERE type='forms_run' AND ts > datetime('now','-3 days') GROUP BY note ORDER BY n DESC LIMIT 10
sql: SELECT COUNT(*) failed_forms, SUM(sent_at IS NULL) no_sent_at FROM messages WHERE channel='form' AND status='failed' AND created_at >= date('now','-2 days')
sql: SELECT key, value FROM kv WHERE key IN ('supply_last','forms_cap_halved_on','forms_paused','paused')

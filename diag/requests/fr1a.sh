sql: SELECT substr(blocked_reason,1,90) why, COUNT(*) n FROM messages WHERE channel='form' AND status='failed' AND created_at >= datetime('now','-3 days') GROUP BY 1 ORDER BY 2 DESC LIMIT 30
sql: SELECT id, substr(blocked_reason,1,110) why, substr(proof_net,1,200) net, substr(proof_level,1,20) lvl FROM messages WHERE channel='form' AND status='failed' AND created_at >= datetime('now','-3 days') AND (blocked_reason LIKE 'no confirmation and the form is unchanged%' OR blocked_reason LIKE 'time limit hit%') ORDER BY id DESC LIMIT 60
sql: SELECT status, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-3 days') GROUP BY 1
leadbot tools.forms_rate --hours 72

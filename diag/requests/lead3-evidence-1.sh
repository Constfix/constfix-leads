sql: SELECT status, (sent_at IS NULL) AS no_sent_at, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(variant,'') NOT IN ('assist','by_hand') AND created_at >= date('now') GROUP BY 1,2
sql: SELECT type, json_extract(data,'$.submitted') AS clicked, COUNT(*) n FROM events WHERE type IN ('form_sent','form_failed','form_sent_unconfirmed') AND ts >= date('now') GROUP BY 1,2
sql: SELECT substr(ts,1,13) h, SUM(type='form_failed' AND json_extract(data,'$.submitted')=1) failed_clicked, SUM(type IN ('form_sent','form_sent_unconfirmed')) sent FROM events WHERE ts >= datetime('now','-24 hours') AND type IN ('form_sent','form_failed','form_sent_unconfirmed') GROUP BY 1 ORDER BY 1
sql: SELECT ts, source, substr(data,1,600) FROM events WHERE type IN ('ch_run','safeagent_run','ico_run','rsh_run') ORDER BY id DESC LIMIT 12
sql: SELECT type, COUNT(*) FROM events WHERE ts >= datetime('now','-24 hours') AND type LIKE '%_run' GROUP BY 1
sql: SELECT reject_reason, COUNT(*) FROM firms WHERE status='rejected' AND checked_at >= datetime('now','-3 days') AND (reject_reason LIKE 'area unknown%' OR reject_reason LIKE 'outside area%') GROUP BY 1
leadbot checker.area --report --days 3 --examples 30
leadbot tools.reject_sample --reason area --n 25 --hours 72

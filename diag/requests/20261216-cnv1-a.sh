# CONV1: where accepted-per-firm goes (48 h)
sql: SELECT datetime('now') now_utc
sql: SELECT status, COALESCE(proof_level,'-') lvl, kind, COUNT(*) n FROM messages WHERE channel='form' AND created_at>=datetime('now','-48 hours') GROUP BY 1,2,3 ORDER BY n DESC
sql: SELECT type, COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE source='forms' AND ts>=datetime('now','-48 hours') GROUP BY type ORDER BY n DESC
sql: SELECT substr(json_extract(data,'$.reason'),1,90) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts>=datetime('now','-48 hours') GROUP BY r ORDER BY n DESC LIMIT 80
sql: SELECT json_extract(data,'$.why') w, COUNT(*) n FROM events WHERE type='form_skipped_quietly' AND ts>=datetime('now','-48 hours') GROUP BY w ORDER BY n DESC
leadbot tools.failure_report --hours 48 --top 30
sql: SELECT category, COUNT(*) n, SUM(firm_id IS NULL) nofirm FROM replies WHERE received_at>=datetime('now','-48 hours') GROUP BY category ORDER BY n DESC
sql: SELECT m.id, m.firm_id, f.domain, m.sent_at, substr(m.blocked_reason,1,110) reason, substr(m.proof_net,1,110) net, (SELECT group_concat(r.category||':'||substr(r.subject,1,40)||'@'||substr(r.received_at,6,11)||'#'||COALESCE(r.firm_id,'-'), ' | ') FROM replies r WHERE (r.firm_id=m.firm_id OR r.from_domain=f.domain) AND r.received_at>=m.sent_at) reps FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='sent' AND m.proof_level='unconfirmed' AND m.sent_at>=datetime('now','-48 hours') ORDER BY m.id DESC
sql: SELECT m.proof_level, COUNT(*) n, SUM(COALESCE(m.blocked_reason,'') LIKE 'sent_unconfirmed%') unconf_reason FROM messages m WHERE m.channel='form' AND m.status='sent' AND m.sent_at>=datetime('now','-7 days') GROUP BY 1

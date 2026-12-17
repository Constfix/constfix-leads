logs leadbot --since 4h --tail 400 --grep Traceback|ERROR|Exception
logs webapp --since 4h --tail 200 --grep Traceback|ERROR|Exception
logs voice-agent --since 4h --tail 200 --grep Traceback|ERROR|Exception
leadbot tools.forms_rate --hours 6
leadbot forms.proof_audit --days 1
sql: SELECT CASE WHEN ts>=datetime('now','-6 hours') THEN 'last6h' ELSE 'yday_same6h' END w, json_extract(data,'$.reason') r, COUNT(*) n FROM events WHERE type='form_skipped' AND (ts>=datetime('now','-6 hours') OR (ts>=datetime('now','-30 hours') AND ts<datetime('now','-24 hours'))) GROUP BY w, r ORDER BY w, n DESC
sql: SELECT CASE WHEN ts>=datetime('now','-6 hours') THEN 'last6h' ELSE 'yday_same6h' END w, type, COUNT(*) n FROM events WHERE type IN ('form_sent','form_sent_unconfirmed','form_failed','form_error','verified','rejected','check_requeued','send_gate') AND (ts>=datetime('now','-6 hours') OR (ts>=datetime('now','-30 hours') AND ts<datetime('now','-24 hours'))) GROUP BY w, type ORDER BY w, type
sql: SELECT strftime('%H', ts) h, COUNT(*) n FROM events WHERE type='verified' AND ts>=datetime('now','-30 hours') GROUP BY substr(ts,1,13) ORDER BY substr(ts,1,13)
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE ts>=datetime('now','-5 hours') AND (type LIKE '%error%' OR type LIKE '%fail%' OR type LIKE 'job_%' OR type LIKE 'warm%' OR type LIKE 'rotation%' OR type LIKE 'morning%') GROUP BY type ORDER BY n DESC
sql: SELECT category, COUNT(*) n, MAX(received_at) last FROM replies WHERE received_at>=datetime('now','-48 hours') GROUP BY category ORDER BY n DESC

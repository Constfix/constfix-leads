# Ray 04:09: what are the 17 'Errors 24h'; where did the 18 by-hand items come from; forms since UK midnight
sql: SELECT ts, substr(data,1,220) d FROM events WHERE type='job_failed' AND ts>=datetime('now','-24 hours') ORDER BY id DESC LIMIT 20
sql: SELECT substr(json_extract(data,'$.job'),1,30) job, COUNT(*) n, MAX(ts) last FROM events WHERE type='job_failed' AND ts>=datetime('now','-24 hours') GROUP BY 1 ORDER BY n DESC
sql: SELECT q.created_at, f.name, substr(q.detail,1,140) d FROM ray_queue q LEFT JOIN firms f ON f.id=q.firm_id WHERE q.kind='form_by_hand' AND q.status='open' ORDER BY q.id
sql: SELECT type, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE type IN ('form_by_hand_added','form_rerouted','form_filtered','requeue_fixed') AND ts>=datetime('now','-24 hours') GROUP BY type
sql: SELECT status, COALESCE(proof_level,'-') p, COUNT(*) n FROM messages WHERE channel='form' AND created_at>=datetime('now','-30 minutes') GROUP BY 1,2

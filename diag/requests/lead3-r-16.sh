leadbot finder.relook --measure --n 20
leadbot finder.relook --report
sql: SELECT status, COUNT(*) FROM firms WHERE corporate_evidence LIKE '%relook_tier%' GROUP BY 1
sql: SELECT ts, substr(data,1,300) FROM events WHERE type='relook_run' ORDER BY id DESC LIMIT 5

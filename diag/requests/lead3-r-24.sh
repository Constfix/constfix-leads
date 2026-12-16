leadbot finder.legal_relook --measure --n 50 --tier L1
leadbot finder.legal_relook --measure --n 50 --tier L3
leadbot finder.legal_relook --measure --n 50 --tier L5
sql: SELECT ts, substr(data,1,250) FROM events WHERE type='ch_relook_run' ORDER BY id DESC LIMIT 6
sql: SELECT f.status, COUNT(*) FROM slug_tries t JOIN firms f ON f.id=t.firm_id WHERE t.kind LIKE 'relook:%' GROUP BY 1

leadbot finder.legal_relook --report
sql: SELECT ts, substr(data,1,400) FROM events WHERE type='legal_relook_run' ORDER BY id DESC LIMIT 3
sql: SELECT f.id, f.name, f.domain, f.status, f.reject_reason, f.channel FROM slug_tries t JOIN firms f ON f.id = t.firm_id WHERE t.kind LIKE 'legal:%' ORDER BY f.id LIMIT 30
sql: SELECT result, COUNT(*) FROM slug_tries WHERE kind LIKE 'legal:%' GROUP BY 1 ORDER BY 2 DESC LIMIT 10

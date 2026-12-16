leadbot finder.relook --report
sql: SELECT status, reject_reason, channel, COUNT(*) FROM firms WHERE corporate_evidence LIKE '%relook_tier%' GROUP BY 1,2,3
sql: SELECT f.id, f.name, f.domain, f.source, f.status, f.reject_reason, f.channel FROM slug_tries t JOIN firms f ON f.id = t.firm_id WHERE t.kind LIKE 'relook:%' ORDER BY f.id LIMIT 40
sql: SELECT ts, substr(data,1,300) FROM events WHERE type IN ('relook_run','ch_relook_run') AND data LIKE '%skipped_no_request%' ORDER BY id DESC LIMIT 5

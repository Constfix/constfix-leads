leadbot finder.relook --report
sql: SELECT status, reject_reason, channel, COUNT(*) FROM firms WHERE corporate_evidence LIKE '%relook_tier%' GROUP BY 1,2,3
sql: SELECT id, name, domain, status, reject_reason, channel FROM firms WHERE corporate_evidence LIKE '%relook_tier%' ORDER BY id LIMIT 40
sql: SELECT ts, substr(data,1,400) FROM events WHERE type IN ('relook_run','ch_relook_run') AND data LIKE '%skipped_no_request%' ORDER BY id DESC LIMIT 5
sql: SELECT result, COUNT(*) FROM slug_tries WHERE kind LIKE 'relook:%' GROUP BY 1 ORDER BY 2 DESC LIMIT 12

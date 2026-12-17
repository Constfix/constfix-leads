sql: SELECT key, substr(value,1,200) v FROM kv WHERE key IN ('job_last:cqc','job_last:schools','job_last:member_search','schools_loaded_on')
sql: SELECT source, status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status, ch ORDER BY source, n DESC
sql: SELECT source, substr(reject_reason,1,50) why, COUNT(*) n FROM firms WHERE (source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner') AND status='rejected' GROUP BY source, why ORDER BY n DESC LIMIT 25
sql: SELECT register, COUNT(*) n, SUM(done) d, SUM(kept) k FROM member_search_terms GROUP BY register
sql: SELECT state, substr(result,1,45) r, COUNT(*) n FROM member_search_members GROUP BY state, r ORDER BY n DESC LIMIT 10
sql: SELECT COUNT(*) n FROM firms WHERE status='found'

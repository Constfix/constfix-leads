sql: SELECT key, value FROM kv WHERE key IN ('job_last:cqc','job_last:schools','job_last:member_search','job_last:ch_bulk','job_last:claude_search','job_last:brave')
sql: SELECT register, COUNT(*) n, SUM(done) d, SUM(found) f, SUM(kept) k, SUM(pages) p FROM member_search_terms GROUP BY register
sql: SELECT state, substr(result,1,60) r, COUNT(*) n FROM member_search_members GROUP BY state, r ORDER BY n DESC
sql: SELECT COUNT(*) n, SUM(company_no IS NOT NULL) with_co FROM member_search_members
sql: SELECT id, status, channel, substr(reject_reason,1,60) why, substr(form_url,1,60) form FROM firms WHERE source='directory:prs' ORDER BY id
sql: SELECT segment, status, COUNT(*) n FROM firms WHERE segment='subcontract_partner' OR (source='ch_bulk' AND created_at > '2026-12-17 14:50') GROUP BY segment, status

sql: SELECT source, status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status, ch ORDER BY source, n DESC
sql: SELECT source, substr(reject_reason,1,60) why, COUNT(*) n FROM firms WHERE source='schools' AND status='rejected' GROUP BY why ORDER BY n DESC LIMIT 15
sql: SELECT f.source, f.segment, m.kind, m.variant, m.status, COUNT(*) n FROM messages m JOIN firms f ON f.id=m.firm_id WHERE (f.segment='subcontract_partner' OR f.source IN ('cqc','schools','directory:prs')) AND m.created_at > '2026-12-17 14:50' GROUP BY f.source, f.segment, m.kind, m.variant, m.status
sql: SELECT register, COUNT(*) n, SUM(done) d, SUM(kept) k FROM member_search_terms GROUP BY register
sql: SELECT key, substr(value,1,250) v FROM kv WHERE key IN ('cqc_rules','job_last:cqc','job_last:schools','job_last:member_search')

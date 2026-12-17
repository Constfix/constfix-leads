sql: SELECT key, substr(value,1,300) v FROM kv WHERE key IN ('job_last:cqc','job_last:schools','job_last:member_search','schools_loaded_on','schools_last_load')
sql: SELECT f.source, f.segment, m.kind, m.channel, m.variant, m.status, COUNT(*) n FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.segment='subcontract_partner' OR f.source IN ('cqc','schools','directory:prs') GROUP BY f.source, f.segment, m.kind, m.channel, m.variant, m.status
sql: SELECT source, status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status, ch ORDER BY source, n DESC
sql: SELECT source, COUNT(*) n FROM firms WHERE status='found' GROUP BY source ORDER BY n DESC LIMIT 12
sql: SELECT COUNT(*) n, MIN(checked_at) a, MAX(checked_at) b FROM firms WHERE checked_at > '2026-12-17 15:00'

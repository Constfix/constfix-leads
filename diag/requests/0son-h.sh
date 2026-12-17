sql: SELECT key, substr(value,1,400) v FROM kv WHERE key IN ('job_last:cqc','job_last:schools','schools_loaded_on','schools_last_load')
sql: SELECT f.source, m.variant, m.status, substr(m.blocked_reason,1,120) why FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.source IN ('cqc','schools','directory:prs') AND m.status IN ('blocked','failed')
sql: SELECT source, status, COALESCE(channel,'-') ch, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status, ch ORDER BY source, n DESC
sql: SELECT source, substr(reject_reason,1,60) why, COUNT(*) n FROM firms WHERE source IN ('cqc','schools') AND status='rejected' GROUP BY source, why ORDER BY n DESC LIMIT 20

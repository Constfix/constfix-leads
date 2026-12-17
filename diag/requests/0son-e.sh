sql: SELECT key, substr(value,1,400) v FROM kv WHERE key IN ('job_last:cqc','job_last:schools','job_last:member_search','cqc_loaded_on','cqc_rules','schools_loaded_on','cqc_last_load')
sql: SELECT source, status, channel, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status, channel
sql: SELECT type, source, COUNT(*) n, MAX(ts) last, substr(MAX(data),1,300) d FROM events WHERE ts > '2026-12-17 15:10' AND (source LIKE 'member_search%' OR source IN ('cqc','schools')) GROUP BY type, source
leadbot finder.cqc --measure

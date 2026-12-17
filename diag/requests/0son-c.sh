sql: SELECT source, status, COUNT(*) n FROM firms WHERE source IN ('cqc','schools','directory:prs') OR segment='subcontract_partner' GROUP BY source, status
sql: SELECT type, source, COUNT(*) n, MAX(ts) last FROM events WHERE ts > '2026-12-17 14:50' AND (source LIKE 'member_search%' OR source IN ('cqc','schools') OR type IN ('cqc_load','schools_added','member_search_crawl','member_search_run','source_error')) GROUP BY type, source
sql: SELECT key, substr(value,1,300) v FROM kv WHERE key LIKE 'cqc%' OR key LIKE 'member_search%' OR key LIKE 'schools%'
logs leadbot --since 20m --tail 40 --grep member_search|cqc|schools

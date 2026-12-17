leadbot finder.member_search --probe --register prs --term croydon
leadbot finder.claude_sites --measure
leadbot finder.brave_pool --measure --n 10
sql: SELECT substr(key,1,60) k, substr(value,1,200) v FROM kv WHERE key LIKE 'finder_used:%2026-12-16%' OR key LIKE 'finder_used:%2026-12-17%' ORDER BY key LIMIT 40
sql: SELECT COUNT(*) FROM firms WHERE name LIKE '%warwick estates%' OR domain LIKE '%warwickestates%'

# R3 round 5: release 6 (2220, deployed 18:24:17 UTC) first check (read-only)
leadbot outreach_mail.send_order --report --n 40 --no-mx
sql: SELECT COUNT(*) AS officers_cached, MAX(updated_at) AS last FROM kv WHERE key LIKE 'officers:%'
sql: SELECT tbl, idx, stat FROM sqlite_stat1 WHERE tbl = 'contact_history'
sql: SELECT type, COUNT(*) AS n, MAX(ts) AS last, substr(MAX(data),1,200) AS sample FROM events WHERE ts >= '2026-12-16 18:20' AND (type LIKE '%slow%' OR type LIKE '%error%' OR type LIKE 'job_fail%' OR type LIKE 'voice%' OR type LIKE 'rates%' OR type LIKE 'mojeek%' OR type LIKE 'claude_sites%' OR type LIKE 'officer%' OR type LIKE 'director%' OR type LIKE 'stats%') GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT provider, COUNT(*) AS rows, ROUND(SUM(cost_usd),4) AS usd FROM spend WHERE ts >= '2026-12-16' GROUP BY provider
leadbot voice.calls --report
leadbot finder.rates --report
leadbot finder.claude_sites --measure
sql: SELECT strftime('%H', created_at) AS h, source, COUNT(*) AS n FROM firms WHERE created_at >= '2026-12-16 10:00' AND source IN ('ch_bulk','companies_house','rmc_agent','claude_ws','ico') GROUP BY h, source ORDER BY h, source
leadbot supply --report
leadbot supply --watch

leadbot finder.rmc_self --report
leadbot finder.agent_relink --report --top 5
leadbot finder.charities --measure
sql: SELECT COALESCE(link_how, 'not judged yet') AS how, COUNT(*), SUM(blocks >= 3) FROM ch_agents WHERE firm_id IS NOT NULL AND state NOT IN ('stale', 'merged') GROUP BY 1 ORDER BY 2 DESC
sql: SELECT key, value FROM kv WHERE key IN ('ch_agents_link_flags:v1', 'job_last:big_managers', 'job_last:rmc_self')
sql: SELECT ts, substr(data, 1, 200) FROM events WHERE type = 'agent_links_flagged' ORDER BY id DESC LIMIT 2

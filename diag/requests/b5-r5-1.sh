leadbot finder.charities --measure
leadbot finder.agent_relink --report --top 10
sql: SELECT COALESCE(link_how, 'not judged yet') AS how, COUNT(*), SUM(blocks >= 3) FROM ch_agents WHERE firm_id IS NOT NULL AND state NOT IN ('stale', 'merged') GROUP BY 1 ORDER BY 2 DESC
sql: SELECT key, value FROM kv WHERE key IN ('ch_agents_link_flags:v1', 'ch_agents_refreshed')

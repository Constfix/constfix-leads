sql: SELECT key, value FROM kv WHERE key IN ('job_last:rmc_self', 'job_last:big_managers') OR key LIKE 'rmc_agents_lookups:%'
sql: SELECT ts, substr(data, 1, 400) FROM events WHERE type = 'rmc_self_run' ORDER BY id DESC LIMIT 2
sql: SELECT value, COUNT(*) FROM kv WHERE key LIKE 'rmc_agent:%' GROUP BY 1 ORDER BY 2 DESC
sql: SELECT e.ts, e.firm_id, f.name, f.domain, f.status, COALESCE(f.channel, '-'), f.reject_reason FROM events e JOIN firms f ON f.id = e.firm_id WHERE e.type = 'rmc_agent_added' ORDER BY e.id
sql: SELECT f.status, COALESCE(f.channel, '-'), COUNT(*) FROM firms f WHERE f.source = 'rmc_agent' AND f.firm_type LIKE 'managing agent (runs % block companies)' GROUP BY 1, 2
sql: SELECT value, COUNT(*) FROM kv WHERE key LIKE 'link_recheck:v1:%' GROUP BY 1
sql: SELECT ts, substr(data, 1, 200) FROM events WHERE type IN ('agent_link_recheck_run', 'agent_link_rechecked') ORDER BY id DESC LIMIT 8

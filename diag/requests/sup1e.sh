sql: SELECT CASE WHEN a.blocks>=5 THEN '5+' WHEN a.blocks>=3 THEN '3-4' ELSE '2' END b, (a.site IS NOT NULL) has_site, COALESCE((SELECT value FROM kv WHERE key='ch_agent_retry:'||a.key),'') retry, (SELECT COUNT(*) FROM kv WHERE key='ch_agent:'||a.key) looked, COUNT(*) n FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' AND a.firm_id IS NULL AND a.state='done' GROUP BY 1,2,3,4 ORDER BY n DESC
sql: SELECT substr(a.done_at,1,13) h, COUNT(*) n FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' AND a.firm_id IS NULL AND a.state='done' GROUP BY 1 ORDER BY 1
sql: SELECT COUNT(*) n, SUM(EXISTS (SELECT 1 FROM firms f WHERE f.website=a.site)) site_is_firm FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' AND a.firm_id IS NULL AND a.site IS NOT NULL
sql: SELECT substr(COALESCE(blocked_reason,''),1,70) why, COUNT(*) n FROM messages WHERE channel='form' AND status='failed' AND created_at >= datetime('now','-48 hours') GROUP BY 1 ORDER BY n DESC LIMIT 25
sql: SELECT substr(created_at,1,13) h, status, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-30 hours') GROUP BY 1,2 ORDER BY 1,2
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= datetime('now','-24 hours') AND type IN ('form_skipped','form_rerouted','form_given_up','form_filtered','channel_changed','park_recovered','form_sent','form_failed') GROUP BY 1 ORDER BY n DESC
sql: SELECT source, status, COUNT(*) n FROM firms WHERE created_at >= datetime('now','-24 hours') GROUP BY 1,2 ORDER BY n DESC LIMIT 30
leadbot tools.forms_rate --hours 24
leadbot forms.retry_gate --report
leadbot finder.value --report

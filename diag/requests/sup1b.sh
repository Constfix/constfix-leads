sql: SELECT status, channel, COALESCE(substr(reject_reason,1,60),'') reason, COUNT(*) n FROM firms WHERE source='rmc_agent' AND firm_type LIKE 'managing agent (runs %block companies)' GROUP BY 1,2,3 ORDER BY n DESC
sql: SELECT f.status, f.channel, m.status mstatus, COUNT(*) n FROM firms f LEFT JOIN messages m ON m.firm_id=f.id AND m.channel='form' WHERE f.source='rmc_agent' AND f.firm_type LIKE 'managing agent (runs %block companies)' GROUP BY 1,2,3
sql: SELECT substr(k.value,1,40) plan, COUNT(*) n FROM kv k WHERE k.key LIKE 'rmc_agent:%' GROUP BY 1 ORDER BY n DESC LIMIT 15
sql: SELECT a.state, CASE WHEN a.firm_id IS NULL THEN '(no firm)' ELSE f.status END fstatus, COALESCE(f.channel,'') ch, COUNT(*) n FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) LEFT JOIN firms f ON f.id=a.firm_id WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' GROUP BY 1,2,3 ORDER BY n DESC
sql: SELECT COALESCE(substr(f.reject_reason,1,70),'') reason, COUNT(*) n FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) JOIN firms f ON f.id=a.firm_id WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' AND f.status='rejected' GROUP BY 1 ORDER BY n DESC LIMIT 15
sql: SELECT m.status, COALESCE(substr(m.blocked_reason,1,60),'') err, COUNT(*) n FROM kv k JOIN ch_agents a ON a.key=substr(k.key,11) JOIN messages m ON m.firm_id=a.firm_id AND m.channel='form' WHERE k.key LIKE 'rmc_agent:%' AND k.value LIKE 'agent_path%' GROUP BY 1,2 ORDER BY n DESC LIMIT 15
sql: SELECT substr(COALESCE(sent_at, created_at),1,10) d, status, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(sent_at, created_at) >= '2026-12-14' GROUP BY 1,2 ORDER BY 1,2
sql: SELECT status, channel, COUNT(*) n FROM firms WHERE status IN ('found','checking','verified') GROUP BY 1,2 ORDER BY n DESC
leadbot supply --report
leadbot tools.forms_rate --hours 24
leadbot forms.retry_gate --report
leadbot finder.value --report
leadbot finder.source_score --report --days 7

# FIND1 g: segment AI empty answers - same firms again (lost) or random (delay)? fact calls with other max_tokens
sql: SELECT n, COUNT(*) firms FROM (SELECT firm_id, COUNT(*) n FROM events WHERE type='segment_llm_error' AND firm_id IS NOT NULL GROUP BY firm_id) GROUP BY n ORDER BY n
sql: SELECT COUNT(DISTINCT e.firm_id) failed_firms, COUNT(DISTINCT v.firm_id) later_judged FROM events e LEFT JOIN events v ON v.firm_id=e.firm_id AND v.id > e.id AND v.source='checker' AND v.type IN ('verified','rejected') AND COALESCE(json_extract(v.data,'$.reason'),'') NOT LIKE 'segment check failed%' WHERE e.type='segment_llm_error'
sql: SELECT substr(json_extract(data,'$.msg'),1,110) m, COUNT(*) n FROM events WHERE type='fact_llm_error' AND ts >= datetime('now','-24 hours') GROUP BY m ORDER BY n DESC LIMIT 6
sql: SELECT json_extract(data,'$.cached') c, json_extract(data,'$.gated') g, COUNT(*) n FROM events WHERE type='segment_ai' AND ts >= datetime('now','-24 hours') GROUP BY c, g
sql: SELECT key, value FROM kv WHERE key LIKE 'check_retry:%' AND value >= '3' LIMIT 5
sql: SELECT COUNT(*) n FROM kv WHERE key LIKE 'check_retry:%' AND value >= '3'

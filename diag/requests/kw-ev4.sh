sql: SELECT substr(ts,1,10) d, SUM(units) units, COUNT(*) n FROM spend WHERE provider='brave' AND ts >= '2026-12-01' GROUP BY 1 ORDER BY 1
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:brave:%' ORDER BY key DESC LIMIT 6
sql: SELECT substr(ts,12,2) hr, note, COUNT(*) n FROM spend WHERE provider='brave' AND ts >= datetime('now','-30 hours') GROUP BY 1,2 ORDER BY 1,2
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key LIKE 'budget%' OR key LIKE 'gap_agent_brave%' OR key LIKE 'portal_search_day' LIMIT 20
sql: SELECT substr(ts,1,16) t, substr(data,1,200) d FROM events WHERE type IN ('discovery_rest','source_error') AND source LIKE 'brave%' AND ts >= datetime('now','-24 hours') ORDER BY id DESC LIMIT 10

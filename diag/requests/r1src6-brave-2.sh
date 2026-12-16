sql: SELECT substr(ts, 1, 13) AS h, note, sum(units) FROM spend WHERE provider = 'brave' GROUP BY 1, 2 ORDER BY 1
sql: SELECT key, value FROM kv WHERE key LIKE 'ch_brave_fallback:%' OR key LIKE 'gap_agent_brave:%' OR key LIKE 'portal_search_day%' OR key LIKE '%brave%' LIMIT 20
sql: SELECT substr(last_run, 1, 13) AS h, count(*) FROM keywords WHERE source = 'brave' AND last_run IS NOT NULL GROUP BY 1 ORDER BY 1
sql: SELECT type, count(*) FROM events WHERE (source LIKE '%brave%' OR type LIKE '%brave%') AND ts >= datetime('now', '-2 days') GROUP BY 1 ORDER BY 2 DESC LIMIT 10
sql: SELECT substr(data, 1, 250) FROM events WHERE type = 'discovery_run' ORDER BY id DESC LIMIT 2

sql: SELECT COALESCE(note,'-') note, substr(ts,1,13) h, COUNT(*) n FROM spend WHERE provider='brave' AND ts >= '2026-12-15' GROUP BY 1,2 ORDER BY 2,1
sql: SELECT ts, substr(data,1,700) FROM events WHERE type='discovery_run' AND ts >= '2026-12-16 00:00' AND ts < '2026-12-16 00:45' ORDER BY id LIMIT 12
sql: SELECT ts, source, substr(data,1,200) FROM events WHERE ts >= '2026-12-16 00:00' AND ts < '2026-12-16 00:40' AND type IN ('ch_bulk_run','agents_run','gap_agents','source_error','discovery_rest') ORDER BY id LIMIT 30
sql: SELECT key, value FROM kv WHERE key LIKE 'budget%' OR key LIKE '%cap_usd%' OR key LIKE 'portal_search_day%' LIMIT 20
sql: SELECT substr(ts,1,7) m, provider, SUM(units) u, ROUND(SUM(cost_usd),2) usd FROM spend WHERE ts >= '2026-12-01' GROUP BY 1,2

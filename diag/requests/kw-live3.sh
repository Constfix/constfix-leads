sql: SELECT ts, ftype, area, stage, ok, in_results, added, round(cost_usd,3) c FROM claude_ws_runs WHERE ts >= datetime('now','-40 minutes') ORDER BY id DESC LIMIT 12
sql: SELECT substr(ts,1,16) t, type, substr(data,1,200) d FROM events WHERE (type LIKE 'claude_search%' OR type='keywords_seeded' OR (type='source_error' AND source LIKE 'keywords%')) AND ts >= datetime('now','-60 minutes') ORDER BY id DESC LIMIT 12
sql: SELECT key, value FROM kv WHERE key LIKE 'job_last:claude%' OR key LIKE 'job:claude%' OR key LIKE 'kwbank%' LIMIT 10
logs leadbot --since 30m --tail 25 --grep claude search|Traceback|kwbank|job claude

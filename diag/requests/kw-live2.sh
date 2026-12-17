sql: SELECT ts, ftype, area, stage, ok, in_results, added, round(cost_usd,3) c, substr(error,1,60) e FROM claude_ws_runs ORDER BY id DESC LIMIT 10
sql: SELECT substr(ts,1,16) t, type, substr(data,1,200) d FROM events WHERE (type LIKE 'claude_search%' OR (type='source_error' AND source LIKE 'keywords%') OR (type='keywords_seeded')) AND ts >= datetime('now','-30 minutes') ORDER BY id DESC LIMIT 12
logs leadbot --since 25m --tail 20 --grep claude search|Traceback|kwbank|Error

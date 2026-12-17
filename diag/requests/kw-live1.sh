leadbot finder.claude_search --report
sql: SELECT substr(ts,1,16) t, type, substr(data,1,220) d FROM events WHERE type IN ('claude_search_gate','claude_search_dedup','claude_search_error','claude_search_skip') AND ts >= datetime('now','-40 minutes') ORDER BY id DESC LIMIT 15
sql: SELECT ts, ftype, area, stage, ok, in_results, added, round(cost_usd,3) c FROM claude_ws_runs ORDER BY id DESC LIMIT 12
logs leadbot --since 20m --tail 30 --grep claude search|claude_search|Traceback|kwbank

# FIND1 f: why 'segment check failed (AI error)' (hides firms from the form step), checker errors where
sql: SELECT substr(json_extract(data,'$.error'),1,120) err, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE type='segment_llm_error' AND ts >= datetime('now','-24 hours') GROUP BY err ORDER BY n DESC LIMIT 10
sql: SELECT strftime('%m-%d %H', ts) h, COUNT(*) n FROM events WHERE type='rejected' AND json_extract(data,'$.reason') LIKE 'segment check failed%' AND ts >= datetime('now','-24 hours') GROUP BY h ORDER BY h
sql: SELECT substr(json_extract(data,'$.error.where'),1,90) w, substr(json_extract(data,'$.error.error'),1,40) e, COUNT(*) n FROM events WHERE type='rejected' AND json_extract(data,'$.reason') LIKE 'checker error%' AND ts >= datetime('now','-24 hours') GROUP BY w, e ORDER BY n DESC LIMIT 10
sql: SELECT json_extract(data,'$.reason') r, COUNT(*) n FROM events WHERE type='rejected' AND source='checker' AND json_extract(data,'$.reason')='no verifiable fact' AND ts >= datetime('now','-6 hours')
leadbot ai_guard --report

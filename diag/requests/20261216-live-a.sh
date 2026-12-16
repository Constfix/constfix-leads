sql: SELECT substr(created_at,1,13) hr, channel, status, COUNT(*) n FROM messages WHERE created_at >= datetime('now','-3 hours') GROUP BY hr, channel, status ORDER BY hr DESC, channel
sql: SELECT MAX(created_at) last_msg, (SELECT MAX(ts) FROM events) last_event, datetime('now') now FROM messages
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE ts >= datetime('now','-1 hour') GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT ts, type, substr(data,1,160) FROM events WHERE type IN ('job_failed','bot_started','started','lane_paused','paused','alert') AND ts >= datetime('now','-3 hours') ORDER BY ts DESC LIMIT 15

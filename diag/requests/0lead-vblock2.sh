df
ps
sql: SELECT type, MAX(ts) AS last FROM events WHERE type LIKE 'assist%' OR type LIKE 'regfinish%' OR type LIKE 'registration_session%' GROUP BY type
sql: SELECT COUNT(*) AS sending FROM messages WHERE status='sending'
sql: SELECT type, ts FROM events WHERE ts >= datetime('now','-45 minutes') AND type LIKE 'voice_%' AND type NOT LIKE 'voice_turn%' ORDER BY ts DESC LIMIT 12

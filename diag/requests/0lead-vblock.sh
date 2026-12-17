sql: SELECT COUNT(*) AS sending FROM messages WHERE status='sending'
sql: SELECT type, MAX(ts) AS last FROM events WHERE type LIKE 'assist%' OR type LIKE 'regfinish%' OR type LIKE 'registration_session%' GROUP BY type
sql: SELECT id, state, started_at, test FROM voice_calls WHERE state IN ('dialing','in_call')
sql: SELECT type, ts FROM events WHERE ts >= datetime('now','-40 minutes') AND (type LIKE 'update%' OR type LIKE 'deploy%' OR type LIKE 'voice_build%') ORDER BY ts DESC LIMIT 10

status
leadbot voice.loopback --report --summary --since-id 360
sql: SELECT max(id) AS last_id, sum(test=1) AS tests, count(*) AS n FROM voice_calls WHERE created_at > datetime('now','-2 hours')

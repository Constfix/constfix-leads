status
sql: SELECT max(id) AS last_call, max(CASE WHEN test=1 THEN id END) AS last_test FROM voice_calls
leadbot voice.loopback --report --summary --since-id 420
leadbot voice.brain --report --since-id 420

status
leadbot voice.loopback --report --max-calls 0
sql: SELECT id, created_at, persona, state, fails, sarah_call_id FROM voice_robot_calls ORDER BY id DESC LIMIT 8
sql: SELECT id, started_at, test, state, outcome, duration_s FROM voice_calls ORDER BY id DESC LIMIT 4
leadbot voice.brain --report

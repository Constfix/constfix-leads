sql: SELECT id, test, state, started_at, ended_at, duration_s, outcome, substr(metrics,1,700) FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT id, substr(transcript,1,3500) FROM voice_calls ORDER BY id DESC LIMIT 1
logs voice-agent --since 12m --tail 120 --grep heard|caller|interrupt|barge|turn|said|stt|scribe|dialogue|gate|vad|rror

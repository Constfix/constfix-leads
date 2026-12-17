sql: SELECT id, state, outcome, started_at, duration_s, substr(metrics,1,700), substr(transcript,1,1500) FROM voice_calls ORDER BY id DESC LIMIT 2
logs voice-agent --since 15m --tail 120

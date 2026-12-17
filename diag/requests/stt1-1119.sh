nproc
stats
sql: SELECT id, test, state, started_at, duration_s, outcome, substr(metrics,1,1500) m FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT id, substr(transcript,1,1800) t FROM voice_calls ORDER BY id DESC LIMIT 2
logs voice-agent --since 40m --tail 150 --grep heard|segment|gap|first|answer|turn|stt|ms

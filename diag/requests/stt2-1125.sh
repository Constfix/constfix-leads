sql: SELECT id, substr(metrics,1,3500) m FROM voice_calls WHERE id=7
sql: SELECT id, substr(transcript,1,3800) t FROM voice_calls WHERE id=7
logs voice-agent --since 60m --tail 120 --grep WARNING|replaced|retry|timeout|reconnect|closed|websocket

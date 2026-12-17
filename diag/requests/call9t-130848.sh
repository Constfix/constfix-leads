sql: SELECT id, substr(transcript,1,6000) FROM voice_calls WHERE id=9
sql: SELECT id, substr(metrics,1,2500) FROM voice_calls WHERE id=9
logs voice-agent --since 20m --tail 150 --grep 13:02|13:03|13:04

logs voice-agent --since 50m --tail 5000 --grep call ended|speech-to-text|stopped on this|recycl|restarting|Traceback
sql: SELECT id, substr(metrics,1,900) AS m FROM voice_calls WHERE id=24

sql: SELECT ts, substr(data,1,180) AS d FROM events WHERE type='voice_error' ORDER BY id DESC LIMIT 6
logs voice-agent --since 25m --grep Error|error|Traceback|refused|failed
status

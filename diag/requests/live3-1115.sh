logs voice-agent --since 25m --tail 80 --grep whisper|leven|added|v4|flash|clips|rror|Traceback|listen
sql: SELECT ts, type, data FROM events WHERE type IN ('voice_added') ORDER BY ts DESC LIMIT 5

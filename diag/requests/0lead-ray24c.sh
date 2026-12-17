logs voice-agent --since 45m --tail 400 --grep scribe|Scribe|stt|STT|transcri|websocket|Error|error|recycl|memory
sql: SELECT id, ts, substr(data,1,200) AS d FROM events WHERE type='voice_error' AND ts >= '2026-12-17 22:28:00' AND ts <= '2026-12-17 22:36:00' ORDER BY id LIMIT 30

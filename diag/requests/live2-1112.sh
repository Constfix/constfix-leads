logs voice-agent --since 20m --tail 80 --grep whisper|ElevenLabs|eleven|voice check|added|v4|flash|ack|listening|error|Error|Traceback
sql: SELECT ts, type, data FROM events WHERE type IN ('voice_added') ORDER BY ts DESC LIMIT 5

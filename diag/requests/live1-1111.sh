logs voice-agent --since 15m --tail 80 --grep "whisper|ElevenLabs|eleven|voice check|added|v4|flash|ack clips|listening|error|Error|Traceback"
sql: SELECT ts, type, data FROM events WHERE type IN ('voice_added') ORDER BY ts DESC LIMIT 5

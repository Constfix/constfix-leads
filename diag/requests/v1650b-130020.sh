sql: SELECT key, substr(value,1,500) FROM kv WHERE key LIKE 'voice.%'
logs voice-agent --since 4m --tail 40 --grep chain|resolv|grace|dialogue|websocket|402|400|rror|re-check

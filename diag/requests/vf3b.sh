ps
status
logs voice-agent --since 15m --tail 80
logs asterisk --since 15m --tail 40
sql: SELECT key, value FROM kv WHERE key IN ('voice_agent_seen')

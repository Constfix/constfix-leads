status
sql: SELECT key, substr(value,1,300) FROM kv WHERE key LIKE 'voice.%'
logs voice-agent --since 8m --tail 30 --grep lock|chain|unavailable|credits|subscription|rror|selftest | hearing

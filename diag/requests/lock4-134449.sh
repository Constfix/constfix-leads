sql: SELECT key, substr(value,1,300) FROM kv WHERE key LIKE 'voice.lock%' OR key LIKE 'voice.unavail%' OR key LIKE 'voice.elevenlabs_resolved'
leadbot supply --report

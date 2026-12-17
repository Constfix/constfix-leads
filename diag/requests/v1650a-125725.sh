leadbot voice.reresolve --report
sql: SELECT key, substr(value,1,400) FROM kv WHERE key LIKE 'voice.%'
logs voice-agent --since 10m --tail 60 --grep chain|resolved|dialogue|scribe|smart|pron|clips|rror|voice

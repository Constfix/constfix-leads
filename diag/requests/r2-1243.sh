logs voice-agent --since 5m --tail 30 --grep chain|resolved|Grace|added|clips|benchmark|refused
sql: SELECT key, value FROM kv WHERE key LIKE 'voice.eleven%'

sql: SELECT key, substr(value,1,300) FROM kv WHERE key LIKE 'voice.eleven%'
sql: SELECT ts, type, substr(data,1,250) FROM events WHERE type IN ('voice_added') ORDER BY id DESC LIMIT 5
logs voice-agent --since 10m --tail 60 --grep leven|clip|Grace|resolved|added|HTTP|probe|speak

sql: SELECT id, test, outcome, started_at, json_extract(metrics,'$.tts_model') AS model, json_extract(metrics,'$.tags_spoken') AS tspk, json_extract(metrics,'$.tags_dropped') AS tdrop, json_extract(metrics,'$.acks') AS acks FROM voice_calls ORDER BY id DESC LIMIT 8
logs voice-agent --since 120m --tail 30 --grep tag|Dialogue|dialogue
leadbot voice.simulate --report --persona all

sql: SELECT id, json_extract(metrics,'$.stt_model'), json_extract(metrics,'$.stt_provider'), json_extract(metrics,'$.hearing'), json_extract(metrics,'$.stt_keyterms'), json_extract(metrics,'$.scribe_fallback') FROM voice_calls ORDER BY id DESC LIMIT 4
logs voice-agent --since 60m --tail 30 --grep scribe|Scribe|hosted hearing|fallback|keyterms

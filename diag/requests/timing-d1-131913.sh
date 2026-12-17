sql: SELECT id, test, state, outcome, created_at, ended_at, json_extract(metrics,'$.first_word_ms'), json_extract(metrics,'$.sarah_talk_s'), json_extract(metrics,'$.caller_talk_s'), json_extract(metrics,'$.reply_gaps_s'), json_extract(metrics,'$.still_there_count'), json_extract(metrics,'$.acks'), json_extract(metrics,'$.holds'), json_extract(metrics,'$.words_per_s') FROM voice_calls ORDER BY id DESC LIMIT 6
sql: SELECT j.key, substr(j.value,1,160) FROM voice_calls, json_each(voice_calls.metrics) j WHERE voice_calls.id=(SELECT MAX(id) FROM voice_calls) AND j.key NOT LIKE 'opening%'
logs voice-agent --since 3h --tail 30 --grep pipecat_asterisk|transport: using|selftest
logs voice-agent --since 3h --tail 60 --grep turn: speech|call ended|acknowledgements|MEDIA_START

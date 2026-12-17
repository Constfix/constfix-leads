sql: SELECT id, test, state, started_at, ended_at, outcome FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT j.key, json_extract(j.value,'$.who'), substr(json_extract(j.value,'$.text'),1,230), substr(json_extract(j.value,'$.note'),1,70) FROM voice_calls, json_each(voice_calls.transcript) j WHERE voice_calls.id=(SELECT max(id) FROM voice_calls)
sql: SELECT j.key, substr(j.value,1,160) FROM voice_calls, json_each(voice_calls.metrics) j WHERE voice_calls.id=(SELECT max(id) FROM voice_calls)

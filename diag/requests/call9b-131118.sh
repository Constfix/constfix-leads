sql: SELECT j.key, json_extract(j.value,'$.who'), substr(json_extract(j.value,'$.text'),1,220), substr(json_extract(j.value,'$.note'),1,60) FROM voice_calls, json_each(voice_calls.transcript) j WHERE voice_calls.id=9
sql: SELECT j.key, substr(j.value,1,200) FROM voice_calls, json_each(voice_calls.metrics) j WHERE voice_calls.id=9

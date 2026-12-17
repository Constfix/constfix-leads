sql: SELECT id, test, outcome, started_at, json_array_length(transcript) AS n FROM voice_calls WHERE id IN (7,8,9)
sql: SELECT c.id, j.key, json_extract(j.value,'$.who') AS who, substr(json_extract(j.value,'$.text'),1,200) AS text, json_extract(j.value,'$.note') AS note, substr(json_extract(j.value,'$.heard_upto'),1,120) AS heard FROM voice_calls c, json_each(c.transcript) j WHERE c.id IN (7,8,9) ORDER BY c.id, j.key
sql: SELECT c.id, j.key, substr(json_extract(j.value,'$.text'),200,250) AS more FROM voice_calls c, json_each(c.transcript) j WHERE c.id IN (7,8,9) AND length(json_extract(j.value,'$.text'))>200 ORDER BY c.id, j.key
sql: SELECT id, json_extract(metrics,'$.opening_natural') AS onat, json_extract(metrics,'$.stt_model') AS stt, json_extract(metrics,'$.barge_ins') AS barge, json_extract(metrics,'$.acks') AS acks, json_extract(metrics,'$.holds') AS holds FROM voice_calls WHERE id IN (7,8,9)
leadbot voice.simulate --report

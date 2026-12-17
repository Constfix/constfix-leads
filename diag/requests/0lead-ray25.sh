sql: SELECT id, test, state, outcome, json_extract(metrics,'$.stt_provider') AS stt, json_extract(metrics,'$.stt_deaf') AS deaf FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 2
sql: SELECT j.key AS n, json_extract(j.value,'$.who') AS who, json_extract(j.value,'$.text') AS text, substr(json_extract(j.value,'$.note'),1,90) AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=(SELECT max(id) FROM voice_calls WHERE test=1)
leadbot voice.quality --report --n 1
status

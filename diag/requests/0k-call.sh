sql: SELECT id, outcome, started_at, ended_at, auto_tag FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 2
sql: SELECT j.key, json_extract(j.value,'$.who') AS who, substr(json_extract(j.value,'$.text'),1,300) AS text, json_extract(j.value,'$.note') AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=(SELECT max(id) FROM voice_calls WHERE test=1) ORDER BY j.key
status

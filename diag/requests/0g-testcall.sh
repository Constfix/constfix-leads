sql: SELECT id, consent_id, state, outcome, started_at, ended_at, duration_s, email_given, auto_tag FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 4
sql: SELECT j.key, json_extract(j.value,'$.who') AS who, substr(json_extract(j.value,'$.text'),1,300) AS text, json_extract(j.value,'$.note') AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=(SELECT max(id) FROM voice_calls WHERE test=1) ORDER BY j.key
sql: SELECT j.key, substr(j.value,1,220) FROM voice_calls v, json_each(v.metrics) j WHERE v.id=(SELECT max(id) FROM voice_calls WHERE test=1)
sql: SELECT substr(summary,1,800) FROM voice_calls WHERE id=(SELECT max(id) FROM voice_calls WHERE test=1)
logs voice-agent --since 20m --grep TIMING|barge|phantom|drop|held|check_reply|blocked|replaced|opening|greeted|cut off|error

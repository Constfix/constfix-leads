sql: SELECT id, state, outcome, started_at, ended_at, duration_s, email_given, auto_tag FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT j.key, json_extract(j.value,'$.who') AS who, substr(json_extract(j.value,'$.text'),1,300) AS text FROM voice_calls v, json_each(v.transcript) j WHERE v.id=(SELECT max(id) FROM voice_calls) ORDER BY j.key
sql: SELECT substr(metrics,1,1500) FROM voice_calls WHERE id=(SELECT max(id) FROM voice_calls)
sql: SELECT substr(summary,1,800) FROM voice_calls WHERE id=(SELECT max(id) FROM voice_calls)
logs voice-agent --since 15m --grep TIMING|barge|phantom|drop|held|check_reply|blocked|seasonal|facts

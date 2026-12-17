sql: SELECT j.key, substr(j.value,1,290) FROM voice_calls v, json_each(v.metrics) j WHERE v.id=26
sql: SELECT j.key, substr(j.value,291,290) FROM voice_calls v, json_each(v.metrics) j WHERE v.id=26 AND length(j.value) > 290
sql: SELECT j.key, substr(j.value,1,290) FROM voice_brain_coach c, json_each(c.notes, '$.faults') j WHERE c.src='live' AND c.call_id=26
sql: SELECT j.key, substr(j.value,1,290) FROM voice_brain_coach c, json_each(c.notes, '$.lessons') j WHERE c.src='live' AND c.call_id=26

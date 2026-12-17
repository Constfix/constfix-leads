sql: SELECT j.key, json_extract(j.value,'$.who') AS who, json_extract(j.value,'$.note') AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=15 ORDER BY j.key
sql: SELECT j.key, substr(j.value,1,220) FROM voice_calls v, json_each(v.metrics) j WHERE v.id=15
logs voice-agent --since 40m --grep opening|greeted|replaced|rule|invented|moved_on|asked again|cut off|segment

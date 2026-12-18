sql: SELECT j.key AS n, json_extract(j.value,'$.who') AS who, json_extract(j.value,'$.text') AS text, substr(json_extract(j.value,'$.note'),1,70) AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=26
leadbot voice.quality --report --n 1
leadbot voice.robot_natural --report

leadbot voice.hearbench --report --detail short
sql: SELECT j.key AS n, json_extract(j.value,'$.who') AS who, substr(json_extract(j.value,'$.text'),1,140) AS text, json_extract(j.value,'$.heard') AS heard, substr(json_extract(j.value,'$.note'),1,80) AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=21 AND j.key BETWEEN 20 AND 34

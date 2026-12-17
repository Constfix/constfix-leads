# SARAH-VOICE lesson 9: does each reply react to what they said, with feeling, before the content? (text only)
sql: SELECT v.id, j.key, json_extract(j.value,'$.who'), substr(json_extract(j.value,'$.text'),1,220) FROM voice_calls v, json_each(v.transcript) j WHERE v.id BETWEEN 20 AND 26 ORDER BY v.id, j.key
leadbot voice.loopback --summary --since-id 360
leadbot voice.loopback --report --max-calls 0
leadbot voice.loopback --report --call 360
leadbot voice.loopback --report --call 363
leadbot voice.loopback --report --call 366
leadbot voice.loopback --report --call 369
leadbot voice.loopback --report --call 372
leadbot voice.loopback --report --call 375
leadbot voice.loopback --report --call 378
leadbot voice.loopback --report --call 381

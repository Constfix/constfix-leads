sql: SELECT v.id, j.key, substr(json_extract(j.value,'$.text'),1,200) FROM voice_calls v, json_each(v.transcript) j WHERE v.test=1 AND v.id BETWEEN 13 AND 30 AND json_extract(j.value,'$.who')='them' ORDER BY v.id, j.key
leadbot voice.loopback --report --summary --since-id 386
leadbot voice.loopback --report --call 389
leadbot voice.loopback --report --call 390
leadbot voice.loopback --report --call 391
leadbot voice.loopback --report --call 392
leadbot voice.loopback --report --call 393
leadbot voice.loopback --report --call 394
leadbot voice.loopback --report --call 395
leadbot voice.loopback --report --call 396
leadbot voice.loopback --report --call 397
leadbot voice.loopback --report --call 398
leadbot voice.loopback --report --call 399
leadbot voice.loopback --report --call 400
leadbot voice.loopback --report --call 401
leadbot voice.loopback --report --call 402
leadbot voice.loopback --report --call 403
leadbot voice.loopback --report --call 404
leadbot voice.loopback --report --call 405
leadbot voice.loopback --report --call 406
leadbot voice.loopback --report --call 407
leadbot voice.loopback --report --call 408
leadbot voice.loopback --report --call 409
leadbot voice.loopback --report --call 410

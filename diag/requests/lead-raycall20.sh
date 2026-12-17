sql: SELECT id, started_at, ended_at, state, outcome, test FROM voice_calls ORDER BY id DESC LIMIT 4
sql: SELECT id, transcript FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 1
sql: SELECT id, metrics FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 1
leadbot voice.quality --report --n 1
status

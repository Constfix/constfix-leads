sql: SELECT id, status, outcome, created_at, answered_at, ended_at, length(transcript) tl FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT id, metrics FROM voice_calls ORDER BY id DESC LIMIT 2
sql: SELECT id, summary FROM voice_calls ORDER BY id DESC LIMIT 2
sql: SELECT id, transcript FROM voice_calls ORDER BY id DESC LIMIT 2
logs voice-agent --since 20m --tail 200 --grep heard|segment|barge|ack|said|turn|gap|first word|error|rror|opening|briefed
leadbot voice.quality --report

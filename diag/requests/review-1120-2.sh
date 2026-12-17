sql: SELECT id, substr(transcript,1,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(transcript,901,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(transcript,1801,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(transcript,2701,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(transcript,3601,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(metrics,1,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(metrics,901,900) FROM voice_calls WHERE id=7
sql: SELECT id, substr(metrics,1801,900) FROM voice_calls WHERE id=7
sql: SELECT id, outcome, length(transcript), length(metrics) FROM voice_calls WHERE id IN (6,7)

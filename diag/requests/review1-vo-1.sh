sql: SELECT state, provider_ref, test, transport, COUNT(*) AS n, MIN(started_at) AS first, MAX(started_at) AS last FROM voice_calls GROUP BY 1,2,3,4
sql: SELECT test, line, state, COUNT(*) AS n FROM call_consent GROUP BY 1,2,3

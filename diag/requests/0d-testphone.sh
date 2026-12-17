sql: SELECT id, state, test, line, withdrawn_at, withdrawn_why, last_outcome, attempts FROM call_consent WHERE test=1 OR line='test'
sql: SELECT id, consent_id, outcome, state, started_at FROM voice_calls WHERE test=1 ORDER BY id DESC LIMIT 5
sql: SELECT id, kind, reason, source, created_at, cleared FROM suppression WHERE reason LIKE 'do not call%' OR reason LIKE 'asked us not to call%' ORDER BY id DESC LIMIT 5

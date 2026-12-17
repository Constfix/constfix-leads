sipreg
sipcontacts
asterisklog
logs asterisk --since 24h --tail 300 --grep matching endpoint|INVITE|constfix-in|Registered|Unregistered|Rejected|identify|anonymous
sql: SELECT id, transport, test, state, outcome, started_at, json_extract(metrics,'$.tts') tts, json_extract(metrics,'$.line_seen') ls FROM voice_calls ORDER BY id DESC LIMIT 6
sql: SELECT id, line, test, state, substr(company,1,30) co FROM call_consent WHERE test=1 OR line='test'

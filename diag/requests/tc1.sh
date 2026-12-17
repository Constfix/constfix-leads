sql: SELECT id, test, state, answered_by, started_at, ended_at, duration_s, outcome, substr(provider_ref,1,60) ref, transport, substr(metrics,1,200) m FROM voice_calls ORDER BY id DESC LIMIT 5
sql: SELECT ts, type, substr(data,1,400) FROM events WHERE type LIKE 'voice%' AND ts > datetime('now','-3 hours') ORDER BY id DESC LIMIT 20
sql: SELECT k, substr(v,1,200), updated_at FROM kv WHERE k LIKE 'voice%'
logs voice-agent --since 2h --tail 200
logs asterisk --since 2h --tail 200
logs leadbot --since 1h --tail 200 --grep voice|call|asterisk|originate|ami|sip|Traceback
ps

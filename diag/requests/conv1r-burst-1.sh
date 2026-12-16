# CONV1: burstone #776 evidence + newest failure groups after release 4 (read-only)
shot 776
sql: SELECT json_extract(e.data,'$.message_id') mid, substr(json_extract(e.data,'$.fixes'),1,600) fixes, substr(json_extract(e.data,'$.auto_answered'),1,400) auto, substr(json_extract(e.data,'$.detail'),1,300) d FROM events e WHERE e.type='form_failed' AND json_extract(e.data,'$.message_id') IN (776,537,450)
leadbot tools.failure_report --hours 6 --top 20
sql: SELECT substr(m.blocked_reason,1,90) r, COUNT(*) n, GROUP_CONCAT(DISTINCT f.domain) doms, MAX(m.id) last_id FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='failed' AND m.created_at>=datetime('now','-6 hours') GROUP BY 1 ORDER BY n DESC LIMIT 25
sql: SELECT status, COUNT(*) n, SUM(COALESCE(proof_level,'') IN ('server','page','email')) acc FROM messages WHERE channel='form' AND created_at>=datetime('now','-6 hours') GROUP BY 1

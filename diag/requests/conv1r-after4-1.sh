# CONV1: burstone (#776) on release 4, and the newest failure groups after release 4 (read-only)
sql: SELECT m.id, m.created_at, m.status, m.proof_level, substr(m.blocked_reason,1,200) r FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.domain='burstone.com' ORDER BY m.id
sql: SELECT f.id, f.status, f.channel, (SELECT value FROM kv WHERE key='form_parked:'||f.id) park, (SELECT value FROM kv WHERE key='form_retry:'||f.id) rt FROM firms f WHERE f.domain='burstone.com'
leadbot forms.outline --message 776
leadbot tools.failure_report --hours 2 --top 25
sql: SELECT substr(m.blocked_reason,1,110) r, COUNT(*) n, GROUP_CONCAT(DISTINCT f.domain) doms, MAX(m.id) last_id FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='failed' AND m.created_at>='2026-12-16 16:40:00' GROUP BY 1 ORDER BY n DESC LIMIT 30
sql: SELECT status, COUNT(*) n, SUM(COALESCE(proof_level,'') IN ('server','page','email')) acc FROM messages WHERE channel='form' AND created_at>='2026-12-16 16:40:00' GROUP BY 1
sql: SELECT json_extract(e.data,'$.message_id') mid, f.domain, substr(json_extract(e.data,'$.fixes'),1,400) fixes, substr(json_extract(e.data,'$.auto_answered'),1,300) auto, substr(json_extract(e.data,'$.detail'),1,200) d FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='form_failed' AND e.ts>='2026-12-16 16:40:00' ORDER BY e.id DESC LIMIT 25
sql: SELECT substr(m.blocked_reason,1,110) r, COUNT(*) n, GROUP_CONCAT(DISTINCT f.domain) doms FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='blocked' AND m.created_at>='2026-12-16 16:40:00' GROUP BY 1 ORDER BY n DESC LIMIT 15

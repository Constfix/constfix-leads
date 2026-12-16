# CONV1: release 11 (deployed 20:08 UTC) - failures and honest skips since, read-only
leadbot tools.failure_report --hours 1 --top 25
sql: SELECT status, COUNT(*) n, SUM(COALESCE(proof_level,'') IN ('server','page','email')) acc FROM messages WHERE channel='form' AND created_at>='2026-12-16 20:08:00' GROUP BY 1
sql: SELECT substr(m.blocked_reason,1,120) r, COUNT(*) n, GROUP_CONCAT(DISTINCT f.domain) doms, MAX(m.id) last_id FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='failed' AND m.created_at>='2026-12-16 20:08:00' GROUP BY 1 ORDER BY n DESC LIMIT 25
sql: SELECT substr(json_extract(e.data,'$.reason'),1,160) r, COUNT(*) n, GROUP_CONCAT(DISTINCT f.domain) doms FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='form_skipped' AND e.ts>='2026-12-16 20:08:00' AND json_extract(e.data,'$.reason') LIKE '%fill honestly%' GROUP BY 1 ORDER BY n DESC LIMIT 25

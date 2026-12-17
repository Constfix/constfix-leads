sql: SELECT COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE type='form_skipped' AND ts >= '2026-12-16 02:00' AND data LIKE '%never books%'
sql: SELECT substr(json_extract(data,'$.reason'),1,110) r, COUNT(*) n FROM events WHERE type='form_skipped' AND ts >= '2026-12-16 02:00' AND data LIKE '%never books%' GROUP BY r ORDER BY n DESC LIMIT 80
sql: SELECT COUNT(DISTINCT e.firm_id) FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='form_skipped' AND e.ts >= '2026-12-16 02:00' AND e.data LIKE '%never books%' AND f.status NOT IN ('contacted','replied')

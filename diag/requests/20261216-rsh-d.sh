# RSH: how many PECR rejects since the housing-provider checks (to size a reject_sample run)
sql: SELECT COUNT(*) n FROM firms WHERE status='rejected' AND reject_reason LIKE 'not confirmed corporate%' AND checked_at >= '2026-12-15 20:50'
sql: SELECT id, name, checked_at FROM firms WHERE status='rejected' AND reject_reason LIKE 'not confirmed corporate%' AND (name LIKE '%housing%' OR name LIKE '%almshouse%' OR name LIKE '%co-operative%' OR name LIKE '%charit%' OR firm_type LIKE '%housing%') ORDER BY checked_at DESC LIMIT 70

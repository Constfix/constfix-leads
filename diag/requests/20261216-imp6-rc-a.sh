# IMP6: RSH first live run + housing-provider PECR rejects to re-check (read-only)
version
leadbot finder.rsh --report
sql: SELECT type, substr(ts,1,16) t, substr(data,1,400) d FROM events WHERE source='rsh' ORDER BY id DESC LIMIT 12
sql: SELECT COUNT(*) n FROM firms WHERE status='rejected' AND reject_reason LIKE 'not confirmed corporate%' AND checked_at < '2026-12-16 06:13:00' AND (name LIKE '%housing%' OR name LIKE '%almshouse%' OR name LIKE '%co-op%' OR name LIKE '%coop%' OR name LIKE '%cooperative%' OR firm_type LIKE '%housing%' OR firm_type LIKE '%almshouse%' OR firm_type LIKE '%co-op%' OR name LIKE '%charit%' OR source='rsh')
sql: SELECT id, name, domain, source, firm_type, score, substr(checked_at,1,16) ck FROM firms WHERE status='rejected' AND reject_reason LIKE 'not confirmed corporate%' AND checked_at < '2026-12-16 06:13:00' AND (name LIKE '%housing%' OR name LIKE '%almshouse%' OR name LIKE '%co-op%' OR name LIKE '%coop%' OR name LIKE '%cooperative%' OR firm_type LIKE '%housing%' OR firm_type LIKE '%almshouse%' OR firm_type LIKE '%co-op%' OR name LIKE '%charit%' OR source='rsh') ORDER BY COALESCE(score,0) DESC LIMIT 120
sql: SELECT k.value, COUNT(*) n FROM kv k WHERE k.key LIKE 'supply_recheck:%' GROUP BY k.value
leadbot supply --report

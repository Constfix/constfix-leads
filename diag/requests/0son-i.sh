sql: SELECT website, substr(reject_reason,1,70) why FROM firms WHERE source='cqc' AND status='rejected' AND (reject_reason LIKE '%ConnectError%' OR reject_reason LIKE 'outside area%' OR reject_reason LIKE 'area unknown%') ORDER BY id LIMIT 30
sql: SELECT web, homes, area FROM cqc_providers WHERE firm_id IN (SELECT id FROM firms WHERE source='cqc' AND reject_reason LIKE 'outside area%') LIMIT 12

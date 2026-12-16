# IMP6 next task: 'area unknown' / 'outside area' rejects - counts and what the checker saw (crawl cache only, no web, no AI)
sql: SELECT substr(reject_reason,1,70) r, COUNT(*) n FROM firms WHERE status='rejected' AND (reject_reason LIKE 'area unknown%' OR reject_reason LIKE 'outside area%') AND checked_at >= datetime('now','-2 days') GROUP BY r ORDER BY n DESC
sql: SELECT source, COUNT(*) n FROM firms WHERE status='rejected' AND (reject_reason LIKE 'area unknown%' OR reject_reason LIKE 'outside area%') AND checked_at >= datetime('now','-2 days') GROUP BY source ORDER BY n DESC
leadbot tools.reject_sample --reason area --n 80 --hours 48

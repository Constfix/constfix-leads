sql: SELECT reject_reason, COUNT(*) n FROM firms WHERE status='rejected' AND reject_reason LIKE 'site unreachable%' AND updated_at >= datetime('now','-2 days') GROUP BY reject_reason ORDER BY n DESC LIMIT 40
sql: SELECT source, COUNT(*) n FROM firms WHERE status='rejected' AND reject_reason LIKE 'site unreachable%' AND updated_at >= datetime('now','-2 days') GROUP BY source ORDER BY n DESC LIMIT 20
leadbot tools.blockprobe --limit 40 --days 2

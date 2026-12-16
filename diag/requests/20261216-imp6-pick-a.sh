# IMP6: picking my next lead-gen task - source yields and supply now (read-only)
leadbot finder.quota --report --days 3
leadbot supply --report
sql: SELECT substr(reject_reason,1,60) r, COUNT(*) n FROM firms WHERE status='rejected' AND checked_at >= datetime('now','-1 day') GROUP BY r ORDER BY n DESC LIMIT 15
sql: SELECT source, COUNT(*) n, SUM(status IN ('verified','contacted')) ok FROM firms WHERE created_at >= datetime('now','-1 day') GROUP BY source ORDER BY n DESC LIMIT 15

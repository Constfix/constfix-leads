leadbot lead_outcomes --report
leadbot lead_outcomes --report --days 7
leadbot finder.coops --measure
sql: SELECT kind, source, first_touch, COUNT(*) FROM lead_outcomes GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 30
sql: SELECT category, COUNT(*) FROM replies WHERE COALESCE(category, '') NOT IN ('bounce', 'ooo', 'autoack', 'newsletter') GROUP BY 1 ORDER BY 2 DESC

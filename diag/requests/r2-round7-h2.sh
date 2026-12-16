sql: SELECT area, COUNT(*) rows, SUM(site IS NOT NULL AND site<>'') site, SUM(sic LIKE '68320%') s68320, SUM(CAST(substr(incorporated,7,4) AS INT)>=2025) young FROM ch_bulk GROUP BY 1 ORDER BY 2 DESC
sql: SELECT COUNT(*) rows, SUM(site IS NOT NULL AND site<>'') site, SUM(skipped IS NOT NULL) skipped FROM ch_bulk
sql: SELECT CASE WHEN CAST(substr(incorporated,7,4) AS INT)>=2025 THEN 'a2025+' WHEN CAST(substr(incorporated,7,4) AS INT)>=2020 THEN 'b2020-24' ELSE 'c<2020' END age, COUNT(*) rows, SUM(site IS NOT NULL AND site<>'') site FROM ch_bulk WHERE sic<>'98000' GROUP BY 1

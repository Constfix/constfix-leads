sql: SELECT status, COUNT(*), SUM(corporate_evidence LIKE '%companies_house%') FROM firms WHERE source='brave' GROUP BY status
sql: SELECT kind, status, COUNT(*) FROM ray_queue WHERE kind='portal' AND detail LIKE 'Found by web search%' GROUP BY 1,2
sql: SELECT found_by, status, COUNT(*), SUM(title IS NOT NULL) FROM portal_subs GROUP BY 1,2
sql: SELECT id, name, domain, status FROM firms WHERE source='brave' AND status IN ('verified','contacted') AND (corporate_evidence IS NULL OR corporate_evidence NOT LIKE '%companies_house%') ORDER BY id LIMIT 80
sql: SELECT id, name, domain, status FROM firms WHERE source='brave' AND (name LIKE '% · %' OR name LIKE '% | %' OR name LIKE '% - %') ORDER BY id DESC LIMIT 40
sql: SELECT COUNT(*) FROM firms WHERE source='brave' AND status='checking'

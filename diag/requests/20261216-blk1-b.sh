sql: SELECT COUNT(*) pcs, SUM(c) rows FROM (SELECT postcode, COUNT(*) c FROM ch_bulk WHERE sic='98000' AND postcode IS NOT NULL GROUP BY postcode HAVING c>=2)
sql: SELECT COUNT(DISTINCT postcode) FROM ch_bulk WHERE sic='98000'
sql: SELECT sic, COUNT(*) n, COUNT(DISTINCT postcode) pcs FROM ch_bulk GROUP BY sic ORDER BY n DESC
sql: SELECT COUNT(DISTINCT postcode) FROM firms WHERE segment='core' AND postcode IS NOT NULL
sql: SELECT id, query FROM keywords WHERE source='companies_house' AND query IN ('sic:98000 Croydon','sic:98000 Guildford','sic:98000 London ~2015','sic:98000 London ~2005','sic:98000 Reading','sic:98000 Bromley')
leadbot finder.guess_sample --sic 98000 --n 50

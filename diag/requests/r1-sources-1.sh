sql: SELECT reject_reason, count(*) AS n, sum(website IS NOT NULL) AS with_site FROM firms WHERE status='rejected' AND (reject_reason LIKE '%compet%' OR reject_reason LIKE '%contractor%' OR reject_reason LIKE '%installer%') GROUP BY 1 ORDER BY 2 DESC LIMIT 20
sql: SELECT substr(updated_at,1,10) AS day, count(*) FROM firms WHERE reject_reason LIKE 'repair contractor that competes%' GROUP BY 1 ORDER BY 1 DESC LIMIT 10
sql: SELECT source, count(*) FROM firms WHERE reject_reason LIKE 'repair contractor that competes%' GROUP BY 1 ORDER BY 2 DESC LIMIT 15
sql: SELECT name, domain, postcode, source, segment FROM firms WHERE reject_reason LIKE 'repair contractor that competes%' ORDER BY updated_at DESC LIMIT 60
sql: SELECT sic, count(*) AS n, sum(state='done') AS looked, sum(site IS NOT NULL) AS sites FROM ch_bulk GROUP BY sic ORDER BY n DESC
sql: SELECT count(*) FROM firms WHERE status='rejected' AND (lower(name) LIKE '%facilit%' OR lower(name) LIKE '%maintenance%' OR lower(name) LIKE '%building services%' OR lower(name) LIKE '%property services%')
sql: SELECT reject_reason, count(*) FROM firms WHERE status='rejected' AND (lower(name) LIKE '%facilit%' OR lower(name) LIKE '%maintenance%' OR lower(name) LIKE '%building services%' OR lower(name) LIKE '%property services%') GROUP BY 1 ORDER BY 2 DESC LIMIT 12
sql: SELECT status, count(*) FROM firms GROUP BY 1 ORDER BY 2 DESC

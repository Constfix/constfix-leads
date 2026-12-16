sql: SELECT state, office, count(*) FROM rmc_self GROUP BY 1,2 ORDER BY 3 DESC LIMIT 15
sql: SELECT via, count(*), count(DISTINCT agent) FROM rmc_self WHERE agent IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 10
sql: SELECT segment, firm_type, count(*) FROM firms WHERE firm_type LIKE '%co-op%' OR firm_type LIKE '%almshouse%' OR firm_type LIKE '%charit%' OR firm_type LIKE '%TMO%' OR firm_type LIKE '%tenant management%' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 15
sql: SELECT reject_reason, count(*) FROM firms WHERE reject_reason LIKE '%charit%' OR reject_reason LIKE '%trust%' OR reject_reason LIKE '%society%' GROUP BY 1 ORDER BY 2 DESC LIMIT 10
sql: SELECT key, substr(value,1,200) FROM kv WHERE key LIKE 'ch_bulk%' LIMIT 10

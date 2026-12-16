sql: SELECT substr(query,1,9) code, COUNT(*) slices, SUM(last_run >= datetime('now','-1 day')) ran_24h, SUM(found) found, SUM(retired) retired FROM keywords WHERE source='companies_house' GROUP BY 1 ORDER BY 3 DESC
sql: SELECT query, runs, found, last_run FROM keywords WHERE source='companies_house' ORDER BY last_run DESC LIMIT 15
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_ch_stats:%' ORDER BY key DESC LIMIT 3
sql: SELECT key, value FROM kv WHERE key LIKE 'guess_daily%' OR key LIKE 'ch_budget%' OR key LIKE 'ch_requests%' OR key LIKE 'ch_calls%' ORDER BY key DESC LIMIT 12
sql: SELECT f.name, f.source, f.status, f.segment FROM firms f WHERE f.status IN ('verified','contacted','replied','approved') AND f.segment='core' AND f.source NOT IN ('companies_house','ch_bulk') AND f.is_corporate=1 ORDER BY f.id DESC LIMIT 700
sql: SELECT segment, COUNT(*) n, SUM(site IS NOT NULL) site, SUM(skipped IS NOT NULL) skipped FROM ch_bulk WHERE state='done' GROUP BY 1
sql: SELECT f.source, COUNT(*) n, SUM(f.status IN ('verified','contacted','replied','approved')) good, SUM(f.channel='form') form FROM firms f WHERE f.source IN ('companies_house','ch_bulk') AND f.created_at >= datetime('now','-14 days') GROUP BY 1
leadbot finder.ch_names --code 68320 --pages 3
leadbot finder.ch_names --code 68310 --pages 3
leadbot finder.ch_names --code 68209 --pages 2

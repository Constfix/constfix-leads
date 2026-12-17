sql: SELECT office, COUNT(*) n, COUNT(DISTINCT postcode) postcodes, SUM(state='done') done FROM rmc_self GROUP BY office ORDER BY n DESC
sql: SELECT n_blocks, COUNT(*) postcodes FROM (SELECT postcode, CASE WHEN COUNT(*)>=50 THEN '50+' WHEN COUNT(*)>=10 THEN '10-49' WHEN COUNT(*)>=5 THEN '5-9' ELSE '3-4' END n_blocks FROM rmc_self WHERE office='shared' GROUP BY postcode) GROUP BY n_blocks
sql: SELECT COUNT(*) agents, SUM(firm_id IS NOT NULL) linked, SUM(blocks) blocks FROM ch_agents
sql: SELECT segment, COUNT(*) n, SUM(status IN ('verified','contacted','replied')) good FROM firms GROUP BY segment ORDER BY n DESC
sql: SELECT COUNT(*) FROM kv WHERE key LIKE 'officers:%'
leadbot finder.cqc --measure
leadbot finder.coops --measure

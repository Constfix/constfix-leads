# BLOCK1: how many residents' block companies (SIC 98000) are skipped (skip_rmc) - read-only
sql: SELECT COUNT(*) AS rmc_rows, SUM(care_of IS NULL OR TRIM(care_of)='') AS no_care_of, SUM(care_of IS NOT NULL AND TRIM(care_of)<>'') AS with_care_of, SUM(state='done') AS done, SUM(skipped='agent seen') AS skipped_agent_seen FROM ch_bulk WHERE sic='98000'
sql: SELECT area, COUNT(*) AS no_care_of FROM ch_bulk WHERE sic='98000' AND (care_of IS NULL OR TRIM(care_of)='') GROUP BY area ORDER BY 2 DESC LIMIT 15
sql: SELECT SUM(CASE WHEN name LIKE '%RTM%' OR name LIKE '%RIGHT TO MANAGE%' THEN 1 ELSE 0 END) AS rtm_named, SUM(CASE WHEN name LIKE '%RESIDENTS%' THEN 1 ELSE 0 END) AS residents_named FROM ch_bulk WHERE sic='98000' AND (care_of IS NULL OR TRIM(care_of)='')
sql: SELECT date(ts) AS d, type, source, COUNT(*) AS runs, SUM(CAST(json_extract(data,'$.skip_rmc') AS INTEGER)) AS skip_rmc FROM events WHERE ts >= datetime('now','-3 days') AND json_extract(data,'$.skip_rmc') IS NOT NULL GROUP BY 1,2,3 ORDER BY 1
sql: SELECT name FROM sqlite_master WHERE type='table' AND name IN ('rmc_self','ch_bulk','ch_agents')

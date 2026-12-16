sql: SELECT f.id, f.name, f.created_at, f.updated_at, f.status, f.source FROM firms f WHERE f.name LIKE 'Fowler%Spenceley%'
sql: SELECT a.key, a.blocks, a.firm_id, a.state, a.done_at, a.refreshed_at, a.site FROM ch_agents a JOIN firms f ON f.id = a.firm_id WHERE f.name LIKE 'Fowler%Spenceley%'
sql: SELECT m.id, m.kind, m.status, m.created_at, m.sent_at, m.personal_line, (m.body LIKE '%Companies House lists%') AS has_line, length(m.body) FROM messages m JOIN firms f ON f.id = m.firm_id WHERE f.name LIKE 'Fowler%Spenceley%'
sql: SELECT ts, type, substr(data, 1, 160) FROM events WHERE firm_id = (SELECT id FROM firms WHERE name LIKE 'Fowler%Spenceley%' LIMIT 1) ORDER BY id LIMIT 25
sql: SELECT type, max(ts) FROM events WHERE type LIKE '%agent%' OR type LIKE '%release%' OR type LIKE '%updater%' OR type LIKE '%startup%' GROUP BY 1 ORDER BY 2 DESC LIMIT 10
sql: SELECT sic, CASE WHEN area IN ('E', 'EC', 'N', 'NW', 'SE', 'SW', 'W', 'WC') THEN 'inner' WHEN area IN ('BR', 'CR', 'DA', 'EN', 'HA', 'IG', 'KT', 'RM', 'SM', 'TW', 'UB', 'WD') THEN 'outer' ELSE 'near' END AS ring, count(*) FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 40
sql: SELECT sic, CASE WHEN substr(incorporated, 7, 4) >= '2024' THEN 'a 2024-26' WHEN substr(incorporated, 7, 4) >= '2018' THEN 'b 2018-23' WHEN substr(incorporated, 7, 4) >= '2005' THEN 'c 2005-17' ELSE 'd older' END AS age, count(*), avg(score) FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL GROUP BY 1, 2 ORDER BY 1, 2
sql: SELECT score, count(*) FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL GROUP BY 1 ORDER BY 1 DESC LIMIT 15
sql: SELECT count(*), sum(skipped IS NOT NULL), sum(site IS NULL AND skipped IS NULL) FROM ch_bulk WHERE state = 'done'
sql: SELECT result, count(*) FROM ico_orgs WHERE state = 'done' GROUP BY 1 ORDER BY 2 DESC LIMIT 10
sql: SELECT count(*), sum(site IS NULL OR site = ''), sum(blocks >= 3 AND (site IS NULL OR site = '')) FROM ch_agents WHERE state IN ('done', 'stale')
sql: SELECT count(*) FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL AND (name LIKE '%LETTING%' OR name LIKE '%BLOCK%' OR name LIKE '%MANAGEMENT%' OR name LIKE '%ESTATES%' OR name LIKE '%PROPERT%' OR name LIKE '%RESIDENTIAL%' OR name LIKE '%LIVING%' OR name LIKE '%HOMES%')
sql: SELECT name, sic, postcode FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL ORDER BY random() LIMIT 25

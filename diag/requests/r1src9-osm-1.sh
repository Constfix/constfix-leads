sql: SELECT status, channel, reject_reason, count(*) FROM firms WHERE source = 'osm' GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 20
sql: SELECT substr(data, 1, 250), ts FROM events WHERE type = 'osm_prefetch' ORDER BY id DESC LIMIT 5
sql: SELECT substr(data, 1, 200), count(*) FROM events WHERE type = 'source_error' AND source = 'osm' GROUP BY 1 ORDER BY 2 DESC LIMIT 8
sql: SELECT key, value FROM kv WHERE key LIKE 'osm%' ORDER BY key LIMIT 25
sql: SELECT query, runs, found, verified, last_run FROM keywords WHERE source = 'osm' AND runs > 0 ORDER BY found DESC LIMIT 25
sql: SELECT count(*), sum(runs > 0), sum(found) FROM keywords WHERE source = 'osm'
sql: SELECT name, domain, status, reject_reason FROM firms WHERE source = 'osm' LIMIT 25

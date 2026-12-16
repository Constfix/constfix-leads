# BUG1 supply: young companies already covered? new_companies + ch_bulk yields; CH request budget; remaining CH slices (read-only)
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type IN ('new_companies','gap_backfill') ORDER BY id DESC LIMIT 12
sql: SELECT key, substr(value,1,300) v FROM kv WHERE key IN ('new_companies_last') OR key LIKE 'gap_%' ORDER BY key LIMIT 20
sql: SELECT sic, COUNT(*) n, SUM(snapshot IS NULL) from_api, SUM(state='done') done, SUM(site IS NOT NULL) site, SUM(incorporated >= '2026-11-16') inc30d, SUM(incorporated >= '2026-11-16' AND site IS NOT NULL) inc30d_site, MIN(incorporated) oldest FROM ch_bulk GROUP BY sic ORDER BY n DESC
sql: SELECT substr(incorporated,1,7) mon, COUNT(*) n, SUM(site IS NOT NULL) site FROM ch_bulk WHERE incorporated >= '2026-06-01' GROUP BY mon ORDER BY mon
sql: SELECT f.status, COUNT(*) n, SUM(f.channel='form') form FROM firms f JOIN ch_bulk b ON b.company_no=f.company_no WHERE b.incorporated >= '2026-11-16' GROUP BY f.status
sql: SELECT substr(query,1,9) code, COUNT(*) n, SUM(last_run IS NULL) never, SUM(last_run >= datetime('now','-14 days')) cooling, SUM(found) found, SUM(verified) verified FROM keywords WHERE source='companies_house' AND retired=0 AND weight>0 GROUP BY code ORDER BY found DESC
sql: SELECT COUNT(*) runs, SUM(json_extract(data,'$.companies')) companies, SUM(json_extract(data,'$.skip_name')) skip_name, SUM(json_extract(data,'$.skip_rmc')) skip_rmc, SUM(json_extract(data,'$.skip_seen')) skip_seen, SUM(json_extract(data,'$.looked_up')) looked_up, SUM(json_extract(data,'$.guessed')) guessed, SUM(json_extract(data,'$.new')) new FROM events WHERE type='ch_run' AND ts >= '2026-12-16 03:38:00'
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:ch_requests:%' ORDER BY key

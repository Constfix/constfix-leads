sql: SELECT ts, substr(data,1,300) FROM events WHERE type='source_error' AND ts>=datetime('now','-6 hours') ORDER BY id DESC LIMIT 5
sql: SELECT ts, firm_id, substr(json_extract(data,'$.reason'),1,90) FROM events WHERE type='form_skipped' AND json_extract(data,'$.reason') LIKE '%booking%' AND ts>=datetime('now','-8 hours') ORDER BY id
sql: SELECT substr(ts,1,15) t10, type, COUNT(*) n FROM events WHERE ts>=datetime('now','-90 minutes') GROUP BY t10, type HAVING n>=3 ORDER BY t10, n DESC
sql: SELECT substr(ts,1,13) h, COUNT(*) n FROM events WHERE type='rejected' AND ts>=datetime('now','-5 hours') AND data LIKE '%429%' GROUP BY h ORDER BY h
sql: SELECT k, substr(v,1,200) FROM kv WHERE k LIKE '%ch_%' OR k LIKE '%companies_house%' OR k LIKE '%budget%' OR k LIKE '%allowance%' ORDER BY k LIMIT 40
sql: SELECT ts, type, substr(data,1,200) FROM events WHERE type IN ('started','rejudge','rejudge_done','checker_rejudge') OR type LIKE 'rejudge%' ORDER BY id DESC LIMIT 12
sql: SELECT substr(ts,1,13) h, source, COUNT(*) n FROM firms WHERE created_at>=datetime('now','-8 hours') GROUP BY h, source ORDER BY h

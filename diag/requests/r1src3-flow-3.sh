leadbot finder.ico --report
leadbot finder.safeagent --report
sql: SELECT substr(data, 1, 200) FROM events WHERE type = 'loosened_recheck' ORDER BY id DESC LIMIT 4
sql: SELECT source, count(*) FROM events WHERE type = 'found' AND ts >= datetime('now', '-24 hours') GROUP BY 1 ORDER BY 2 DESC LIMIT 20
sql: SELECT substr(ts, 1, 10) AS d, count(*), count(DISTINCT firm_id) FROM events WHERE type = 'form_sent' GROUP BY 1 ORDER BY 1 DESC LIMIT 5
sql: SELECT count(*) FROM kv WHERE key LIKE 'dir_seen:tpo:%'

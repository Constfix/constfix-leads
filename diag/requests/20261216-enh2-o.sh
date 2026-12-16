version
sql: SELECT ts, substr(data,1,250) d FROM events WHERE type='rejudge' ORDER BY id DESC LIMIT 4
sql: SELECT COUNT(*) n, substr(key,1,10) k FROM kv WHERE key LIKE 'rejudge:%' GROUP BY 2
leadbot checker.rejudge --report --limit 3000 --examples 50

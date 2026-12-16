version
sql: SELECT * FROM app_settings WHERE key LIKE 'rejudge%'
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type='rejudge' OR (type='rejected' AND source='rejudge') ORDER BY id DESC LIMIT 5
sql: SELECT COUNT(*) n FROM kv WHERE key LIKE 'rejudge:%'

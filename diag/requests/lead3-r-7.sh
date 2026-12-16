sql: SELECT ts, substr(data,1,400) FROM events WHERE type='ico_run' ORDER BY id DESC LIMIT 8
sql: SELECT state, COUNT(*) FROM ico_register GROUP BY 1
sql: SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'ico%'

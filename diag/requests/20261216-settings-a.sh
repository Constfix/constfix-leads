# Ray 05:18: changed form target 500 -> 1000 in Settings, Forms page still says 500
sql: SELECT * FROM app_settings
sql: SELECT * FROM app_settings_log ORDER BY rowid DESC LIMIT 15
sql: SELECT ts, type, substr(data,1,200) d FROM events WHERE type LIKE '%setting%' AND ts >= datetime('now','-3 hours') ORDER BY id DESC LIMIT 15

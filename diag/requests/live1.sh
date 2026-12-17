uptime
ps
free
df
logs leadbot --since 8h --tail 300 --grep Traceback|Error|Killed|MemoryError|started|restart
sql: SELECT COUNT(*) n, SUM(team_briefed) briefed, SUM(state='ok') ok, SUM(state='held') held, SUM(state='withdrawn') withdrawn, MAX(imported_at) last_import FROM call_consent
sql: SELECT ts, type, substr(data,1,300) FROM events WHERE type LIKE 'voice%' ORDER BY id DESC LIMIT 25
sql: SELECT ts, type, substr(data,1,200) FROM events WHERE type IN ('started','stopped','crash','mailbox_restarted') ORDER BY id DESC LIMIT 15
voice.calls --report

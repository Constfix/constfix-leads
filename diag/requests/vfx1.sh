uptime
ps
free
df
nproc
stats
logs leadbot --since 6h --tail 600 --grep Traceback|Error|Killed|MemoryError|started|signal|exited|rescue|backfill
sql: SELECT ts, type, substr(data,1,160) FROM events WHERE type IN ('started','stopped','crashed') ORDER BY id DESC LIMIT 20
sql: SELECT ts, type, substr(data,1,250) FROM events WHERE type LIKE 'voice%' ORDER BY id DESC LIMIT 25
sql: SELECT key, value FROM kv WHERE key IN ('voice_agent_seen','first_run_on','tracking_backfill')
leadbot voice.calls --report

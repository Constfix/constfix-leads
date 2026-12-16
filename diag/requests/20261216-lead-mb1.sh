sql: SELECT ts, type, substr(data,1,400) d FROM events WHERE type IN ('mailbox_stopped','bounce_hard','bounce_soft','mailbox_resumed') AND ts >= date('now','-1 day') ORDER BY ts DESC LIMIT 8
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='ch_run' ORDER BY ts DESC LIMIT 3

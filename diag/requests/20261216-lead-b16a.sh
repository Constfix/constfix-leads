nproc
stats
leadbot supply --report
sql: SELECT substr(ts,1,16) t, type, substr(data,1,120) d FROM events WHERE type IN ('form_sent','form_failed','form_sent_unconfirmed','form_found_again','form_refound','safeagent_run','started') AND ts >= datetime('now','-12 minutes') ORDER BY ts DESC LIMIT 25
leadbot forms.relook --report

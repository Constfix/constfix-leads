leadbot voice.loopback --report --persona silent --max-calls 1 --wait 0
leadbot voice.loopback --report --persona talks_over --max-calls 1 --wait 0
leadbot voice.loopback --report --persona no_thanks --max-calls 1 --wait 0
leadbot voice.loopback --report --persona who_is_this --max-calls 1 --wait 0
sql: SELECT provider, note, COUNT(*) n, ROUND(SUM(cost_usd),4) usd, SUM(units) units FROM spend WHERE note LIKE 'voice_robot%' OR note='voice_call' GROUP BY provider, note

sql: SELECT id, ts, provider, units, round(cost_usd,6) AS usd, round(cost_usd*1000000.0/units,2) AS usd_per_mtok, substr(note,1,30) AS note FROM spend WHERE ts >= '2026-12-17 20:00:00' AND (note LIKE 'voice_robot_sarah%' OR note LIKE 'voice_call%') ORDER BY id DESC LIMIT 60
logs voice-agent --since 60m --tail 5000 --grep restarting in place|selftest . versions|voice_error|LLMError|anthropic 4
leadbot voice.loopback --report --call 308
leadbot voice.loopback --report --call 310
leadbot voice.loopback --report --call 312
leadbot voice.loopback --report --call 314

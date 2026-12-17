status
leadbot voice.loopback --report --summary
leadbot voice.robot_natural --report
sql: SELECT provider, ROUND(SUM(cost_usd), 3) AS usd, COUNT(*) AS n FROM spend WHERE ts >= datetime('now', '-1 day') GROUP BY provider ORDER BY usd DESC
sql: SELECT substr(ts, 1, 7) AS month, provider, ROUND(SUM(cost_usd), 2) AS usd FROM spend WHERE ts >= '2026-12-01' AND provider IN ('llm', 'llm_robot', 'anthropic_lines', 'claude_search', 'opus_brain') GROUP BY month, provider
sql: SELECT COUNT(*) AS test_calls, MAX(id) AS newest FROM voice_calls WHERE test=1

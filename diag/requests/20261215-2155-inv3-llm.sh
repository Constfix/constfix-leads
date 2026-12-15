# INV3: why every fact AI call fails (fact_llm_error 1460x, data only says LLMError)
sql: SELECT substr(ts,1,10) d, provider, COUNT(*) n, ROUND(SUM(cost_usd),4) usd, MIN(substr(ts,12,5)) first, MAX(substr(ts,12,5)) last FROM spend WHERE ts >= '2026-12-01' GROUP BY 1,2 ORDER BY 1,2
sql: SELECT substr(note,1,40) purpose, COUNT(*) n, ROUND(SUM(cost_usd),4) usd, MAX(substr(ts,1,16)) last FROM spend WHERE provider='llm' GROUP BY 1 ORDER BY last DESC LIMIT 20
sql: SELECT substr(ts,1,16) t, type, substr(data,1,200) d FROM events WHERE type IN ('llm_error','health','health_check','llm_check','budget_alert','golive_check') ORDER BY id DESC LIMIT 15
logs leadbot --since 48h --tail 5000 --grep AI cap|not configured|anthropic 4|anthropic 5|openai 4|LLMError|llm

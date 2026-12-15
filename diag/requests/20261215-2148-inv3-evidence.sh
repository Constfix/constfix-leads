# INV3: legacy (proof NULL) evidence, original proof net per send, fact_llm_error, form_error, source_error
sql: SELECT json_extract(e.data,'$.message_id') mid, e.type, substr(e.ts,12,5) t, substr(json_extract(e.data,'$.detail'),1,130) detail FROM events e WHERE e.type IN ('form_sent','form_sent_unconfirmed') AND e.ts >= '2026-12-15' AND e.ts < '2026-12-15 16:45' ORDER BY e.id
sql: SELECT json_extract(e.data,'$.message_id') mid, json_extract(e.data,'$.proof') p, substr(json_extract(e.data,'$.net'),1,90) net, substr(json_extract(e.data,'$.detail'),1,70) detail FROM events e WHERE e.type IN ('form_sent','form_sent_unconfirmed') AND e.ts >= '2026-12-15 16:44' ORDER BY e.id
sql: SELECT substr(data,1,110) d, COUNT(*) n, MIN(substr(ts,12,5)) first, MAX(substr(ts,12,5)) last FROM events WHERE type='fact_llm_error' AND ts >= '2026-12-15' GROUP BY substr(data,1,110) ORDER BY n DESC LIMIT 15
sql: SELECT substr(ts,6,11) t, firm_id, substr(data,1,220) d FROM events WHERE type IN ('form_error','source_error') AND ts >= '2026-12-15' ORDER BY id LIMIT 40
sql: SELECT key, substr(value,1,80) v FROM kv WHERE key LIKE 'llm%' OR key LIKE 'budget%' OR key LIKE 'spend%' ORDER BY key LIMIT 40
sql: SELECT substr(ts,1,13) h, type, COUNT(*) n FROM events WHERE type IN ('fact_llm_error','form_sent','form_failed','form_sent_unconfirmed') AND ts >= '2026-12-15 10:00' GROUP BY 1,2 ORDER BY 1,2
logs leadbot --since 3h --tail 5000 --grep llm|LLM|anthropic|openai|429|quota|budget

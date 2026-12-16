sql: SELECT substr(ts,1,13) h, type, count(*) n FROM events WHERE type IN ('segment_llm_error','segment_llm_retry') AND ts>=datetime('now','-30 hours') GROUP BY h, type ORDER BY h
sql: SELECT substr(json_extract(data,'$.error'),1,90) e, count(*) n FROM events WHERE type='segment_llm_error' AND ts>=datetime('now','-24 hours') GROUP BY e ORDER BY n DESC LIMIT 12
sql: SELECT ts, firm_id, data FROM events WHERE type='segment_llm_error' AND ts>='2026-12-16 11:24' ORDER BY id DESC LIMIT 10
sql: SELECT ts, firm_id, data FROM events WHERE type='segment_llm_retry' ORDER BY id DESC LIMIT 10
sql: SELECT json_extract(data,'$.ok') ok, substr(json_extract(data,'$.first'),1,70) f, count(*) n FROM events WHERE type='segment_llm_retry' GROUP BY ok, f ORDER BY n DESC LIMIT 10
sql: SELECT substr(ts,1,13) h, note, count(*) n, sum(CASE WHEN round((cost_usd*1000000-units)/4.0) >= 249 THEN 1 ELSE 0 END) cut250, sum(CASE WHEN round((cost_usd*1000000-units)/4.0) >= 1000 THEN 1 ELSE 0 END) cut1024, round(avg((cost_usd*1000000-units)/4.0),1) avg_out, round(avg(units-(cost_usd*1000000-units)/4.0),0) avg_in, round(sum(cost_usd),3) usd FROM spend WHERE provider='llm' AND ts>=datetime('now','-30 hours') GROUP BY h, note ORDER BY h
sql: SELECT CAST(round((cost_usd*1000000-units)/4.0) AS INT) tout, count(*) n FROM spend WHERE provider='llm' AND note='checker:segment' AND ts>='2026-12-16 11:24' GROUP BY tout ORDER BY n DESC LIMIT 30
sql: SELECT note, count(*) n, round(sum(cost_usd),3) usd, round(avg((cost_usd*1000000-units)/4.0),1) avg_out FROM spend WHERE provider='llm' AND ts>=datetime('now','-24 hours') GROUP BY note ORDER BY usd DESC
sql: SELECT substr(ts,1,10) d, count(*) n, round(sum(cost_usd),2) usd FROM spend WHERE provider='llm' AND ts>='2026-12-01' GROUP BY d ORDER BY d
sql: SELECT json_extract(data,'$.cached') c, json_extract(data,'$.gated') g, count(*) n FROM events WHERE type='segment_ai' AND ts>=datetime('now','-24 hours') GROUP BY c, g
logs leadbot --since 24h --tail 30 --grep anthropic 400|thinking|prefill

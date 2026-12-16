sql: SELECT substr(ts,1,13) h, type, count(*) n FROM events WHERE type IN ('fact_llm_error','fact_llm_skip') AND ts>=datetime('now','-48 hours') GROUP BY h, type ORDER BY h
sql: SELECT substr(ts,1,13) h, count(*) n, round(sum(cost_usd),3) usd, round(avg((cost_usd*1000000-units)/4.0),1) avg_out FROM spend WHERE provider='llm' AND note='checker:fact' AND ts>=datetime('now','-48 hours') GROUP BY h ORDER BY h
sql: SELECT substr(json_extract(data,'$.msg'),1,90) m, count(*) n FROM events WHERE type='fact_llm_error' AND ts>=datetime('now','-48 hours') GROUP BY m ORDER BY n DESC LIMIT 8
sql: SELECT max(ts) FROM events WHERE type='fact_llm_error'
sql: SELECT max(ts) FROM spend WHERE note='checker:fact'
leadbot ai_guard --report
sql: SELECT substr(ts,1,13) h, note, count(*) n, round(avg((cost_usd*1000000-units)/4.0),1) avg_out FROM spend WHERE provider='llm' AND ts>='2026-12-16 13:50' GROUP BY h, note ORDER BY h

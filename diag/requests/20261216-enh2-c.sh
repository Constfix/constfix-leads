sql: SELECT source, status, COUNT(*) n FROM firms WHERE source LIKE '%propertymark%' GROUP BY 1,2
sql: SELECT key, substr(value,1,120) v FROM kv WHERE key LIKE '%propertymark%' LIMIT 10
sql: SELECT COUNT(*) n FROM events WHERE source LIKE '%propertymark%' OR data LIKE '%propertymark.co.uk%'

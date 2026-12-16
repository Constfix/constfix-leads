sql: SELECT kind, substr(value,1,4) AS v, reason FROM suppression WHERE kind='phone' AND value LIKE '%2032908568%'
sql: SELECT COUNT(*) FROM call_consent

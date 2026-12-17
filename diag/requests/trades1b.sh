sql: SELECT firm_id, ts, substr(data,1,1500) FROM events WHERE type='verified' AND firm_id IN (4469,4518,1196,799) ORDER BY id DESC LIMIT 6

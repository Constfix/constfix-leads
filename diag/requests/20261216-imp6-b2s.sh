shot 703
shot 687
sql: SELECT m.id, substr(e.ts,12,8) t, e.type, substr(e.data,1,700) d FROM messages m JOIN events e ON e.firm_id=m.firm_id AND e.ts >= datetime(m.created_at, '-10 minutes') AND e.type LIKE 'form%' WHERE m.id IN (703,687) ORDER BY e.id LIMIT 12

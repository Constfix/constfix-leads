sql: SELECT id, name, domain, source, segment, firm_type, channel, status, big_blocks, company_no, substr(potential_why,1,200) pw, score FROM firms WHERE id=3305
sql: SELECT key, label, blocks, firm_id, state FROM ch_agents WHERE firm_id=3305 OR key LIKE 'arcadia%'
sql: SELECT ts, substr(data,1,900) d FROM events WHERE type='verified' AND firm_id=3305 ORDER BY id DESC LIMIT 1
sql: SELECT company_no, name, sic, area, care_of FROM ch_bulk WHERE name_norm LIKE 'arcadia law%' OR company_no=(SELECT company_no FROM firms WHERE id=3305)

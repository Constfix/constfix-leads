# RSH: why registered providers in Ray's past forms were 'not confirmed corporate' (events of the checker)
sql: SELECT type, COUNT(*) n FROM events WHERE firm_id IN (223,245,605,696,755,804,732,449,717,417,421,763,794,133,199,395) GROUP BY type ORDER BY n DESC
sql: SELECT firm_id, type, substr(ts,1,16) t, substr(data,1,900) d FROM events WHERE firm_id IN (223,245,605,696,755,804,732,449) AND type IN ('rejected','checked','check_rejected','reject') ORDER BY id DESC LIMIT 12
sql: SELECT id, name, website, company_no, company_type, is_corporate, substr(corporate_evidence,1,300) ev, checked_at FROM firms WHERE id IN (223,245,605,696,755,804,732,449,717,417,421,763)

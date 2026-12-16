# CONV1: 'Message *' read as unfillable - the stored fields of those firms (read-only)
sql: SELECT f.id, f.domain, substr(f.form_notes, instr(f.form_notes,'"fields"'), 1400) flds FROM firms f WHERE f.id IN (1915,1895,2555,2396)
sql: SELECT f.id, f.domain, substr(f.form_notes, instr(f.form_notes,'"fields"'), 1400) flds FROM firms f WHERE f.id IN (213,2168,2313,1715)
sql: SELECT m.id, m.firm_id, m.status, substr(m.blocked_reason,1,120) r FROM messages m WHERE m.channel='form' AND m.firm_id IN (1915,1895,2555,2396,213,2168,2313,1715,2343,3069,2729,3601,4202,4040) ORDER BY m.id DESC LIMIT 30

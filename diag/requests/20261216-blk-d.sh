# BLOCKERS: field lists of Ray's live cases (one row per field) + their proof shots
sql: SELECT f.domain, substr(j.value,1,220) field FROM firms f, json_each(f.form_notes, '$.fields') j WHERE f.domain IN ('keystagecic.co.uk','breckergrossmith.co.uk','burstone.com','londonrealestateoffice.co.uk') ORDER BY f.domain, j.key
sql: SELECT f.domain, json_extract(f.form_notes,'$.multi_step') ms, substr(json_extract(f.form_notes,'$.auto_answers'),1,400) auto FROM firms f WHERE f.domain IN ('keystagecic.co.uk','breckergrossmith.co.uk','burstone.com','londonrealestateoffice.co.uk')
sql: SELECT e.firm_id, substr(json_extract(e.data,'$.fixes'),1,500) fixes FROM events e WHERE e.type='form_failed' AND json_extract(e.data,'$.message_id') IN (562, 552, 537, 555)
shot 562
shot 552
shot 537
shot 555

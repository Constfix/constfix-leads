# CONV1 restarted: CF7 validation_failed pictures + the field words (read-only)
sql: SELECT m.id, f.domain, substr(m.blocked_reason,1,300) r, substr(json_extract(e.data,'$.fixes'),1,400) fixes, substr(json_extract(e.data,'$.auto_answered'),1,300) auto FROM messages m JOIN firms f ON f.id=m.firm_id LEFT JOIN events e ON e.type='form_failed' AND json_extract(e.data,'$.message_id')=m.id WHERE m.id IN (607,523,423,682)
sql: SELECT f.domain, substr(f.form_notes, instr(f.form_notes,'"fields"'), 1500) flds FROM firms f WHERE f.domain IN ('mdbespokesolutions.com','nriglobalservices.com','avanton.co.uk')
shot 607
shot 523
shot 423

# BUG1: doubtful re-judge drops, rest of the checker's notes (read-only)
sql: SELECT e.firm_id, f.domain, substr(e.data,700,1400) d FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='verified' AND f.domain IN ('vmlettings.uk','jvpropertyservices.co.uk','yorkstreethomes.com','safexservices.co.uk') ORDER BY e.id
sql: SELECT e.firm_id, f.domain, e.type, substr(e.data,1,300) d FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type IN ('found','landlord_requeued','rejected') AND f.domain IN ('vmlettings.uk','jvpropertyservices.co.uk','yorkstreethomes.com','safexservices.co.uk') ORDER BY e.id
sql: SELECT id, name, domain, source, website, substr(form_notes,1,300) fn FROM firms WHERE domain IN ('vmlettings.uk','jvpropertyservices.co.uk','yorkstreethomes.com','safexservices.co.uk')

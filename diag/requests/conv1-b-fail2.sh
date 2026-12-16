sql: SELECT m.id, m.created_at, f.domain, substr(e.data,1,1200) d FROM messages m JOIN firms f ON f.id=m.firm_id LEFT JOIN events e ON e.type IN ('form_failed','form_sent','form_sent_unconfirmed') AND json_extract(e.data,'$.message_id')=m.id WHERE m.id IN (808,586,555,552,664,559,330,780,715,668,541,483,451,412,603)
sql: SELECT f.domain, substr(f.form_url,1,90) u, substr(f.form_notes,1,1500) n FROM firms f WHERE f.domain IN ('mu-property.com','primelondonresidential.com','londonrealestateoffice.co.uk','breckergrossmith.co.uk','doganpropertycompliance.com','vitolivingestates.co.uk','alixproperty.co.uk','resadore.com','perfectstaymanagement.com','boxfreshliving.com')
sql: SELECT ts, type, substr(data,1,200) FROM events WHERE type IN ('release','deploy','updater_deployed','version') ORDER BY id DESC LIMIT 8
sql: SELECT type, COUNT(*) FROM events WHERE ts>=datetime('now','-48 hours') AND type LIKE 'form_requeue%' GROUP BY type
shot 808
shot 586
shot 780

# REVIEW1 r10: the one firm row whose website / form_url is on a TPO / RICS host
sql: SELECT id, name, source, status, channel, website, form_url, updated_at FROM firms WHERE website LIKE '%tpos.co.uk%' OR website LIKE '%ricsfirms.com%' OR form_url LIKE '%tpos.co.uk%' OR form_url LIKE '%ricsfirms.com%'
sql: SELECT m.id, m.channel, m.kind, m.status, m.sent_at, substr(m.mailbox,1,90) target FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.website LIKE '%tpos.co.uk%' OR f.website LIKE '%ricsfirms.com%' OR f.form_url LIKE '%tpos.co.uk%' OR f.form_url LIKE '%ricsfirms.com%'

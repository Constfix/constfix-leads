# CONV1: the biggest our-side groups left after release 4 ('Send did nothing', required box empty, gravity) - read-only
sql: SELECT m.id, f.domain, m.created_at, m.mailbox, substr(m.blocked_reason,1,120) r FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='failed' AND m.created_at>='2026-12-16 06:00:00' AND (m.blocked_reason LIKE 'no confirmation and the form is unchanged%' OR m.blocked_reason LIKE 'error or validation message%' OR m.blocked_reason LIKE 'error shown%' OR m.blocked_reason LIKE 'browser validation%') ORDER BY m.id DESC LIMIT 30
sql: SELECT json_extract(e.data,'$.message_id') mid, f.domain, substr(json_extract(e.data,'$.send_button'),1,160) sb, substr(json_extract(e.data,'$.net'),1,160) net, substr(json_extract(e.data,'$.fixes'),1,300) fixes, substr(json_extract(e.data,'$.auto_answered'),1,200) auto FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='form_failed' AND e.ts>='2026-12-16 06:00:00' AND json_extract(e.data,'$.detail') LIKE 'no confirmation and the form is unchanged%' ORDER BY e.id DESC LIMIT 12
leadbot forms.outline --message 891
leadbot forms.outline --message 869
leadbot forms.outline --message 886
leadbot forms.outline --message 821

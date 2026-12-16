# CONV1: real controls of failed choice forms (outline, read-only) + R11/R3 evidence
leadbot forms.outline --message 808
leadbot forms.outline --message 812
leadbot forms.outline --message 778
leadbot forms.outline --message 776
leadbot forms.outline --message 610
leadbot forms.outline --message 454
sql: SELECT m.id, m.created_at, f.domain, m.status, substr(m.blocked_reason,1,260) r FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at>=datetime('now','-72 hours') AND m.blocked_reason LIKE '%can''t fill honestly%' ORDER BY m.id DESC LIMIT 40
sql: SELECT e.firm_id, f.domain, e.ts, substr(json_extract(e.data,'$.reason'),1,260) r FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='form_skipped' AND e.ts>=datetime('now','-72 hours') AND json_extract(e.data,'$.reason') LIKE '%can''t fill honestly%' ORDER BY e.id DESC LIMIT 40
sql: SELECT f.id, f.domain, f.channel, f.status, substr(json_extract(f.form_notes,'$.unfillable_required'),1,200) u, substr(f.form_notes, instr(f.form_notes,'"fields"'), 700) flds FROM firms f WHERE f.form_notes LIKE '%unfillable_required%' AND json_extract(f.form_notes,'$.unfillable_required') LIKE '%essage%' LIMIT 12
sql: SELECT f.channel, COUNT(*) n, GROUP_CONCAT(f.id) ids FROM firms f WHERE f.status IN ('verified','contacted') AND (f.form_notes LIKE '%outside the forms%' OR f.form_notes LIKE '%no other form on the page%') GROUP BY 1
sql: SELECT f.id, f.domain, f.channel, f.form_url, substr(json_extract(f.form_notes,'$.captcha_signals'),1,300) s, json_extract(f.form_notes,'$.captcha_kind') k FROM firms f WHERE f.status='verified' AND (f.form_notes LIKE '%outside the forms%' OR f.form_notes LIKE '%no other form on the page%') ORDER BY f.id DESC LIMIT 25
sql: SELECT m.id, f.domain, m.created_at, substr(m.blocked_reason,1,160) r FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at>=datetime('now','-72 hours') AND m.blocked_reason LIKE '%multi-step%' ORDER BY m.id DESC LIMIT 20

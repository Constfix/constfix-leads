sql: SELECT kind, value, source, substr(reason,1,50) reason, created_at FROM suppression WHERE value IN ('pbm-property.com','lmvproperty.co.uk','lmv properties','austinrees.com','austinrees.co.uk','madisonbrook.com','madisonbrook.co.uk','hunters-group.co.uk','hunters.com','great portland property group') ORDER BY value, kind
sql: SELECT source, COUNT(*) n, MAX(created_at) last FROM suppression GROUP BY source ORDER BY n DESC
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type IN ('exclusions_synced','replied_synced') ORDER BY id DESC LIMIT 4
sql: SELECT COUNT(*) n, MIN(contacted_on), MAX(contacted_on) FROM contact_history WHERE source='forms_used:replied' AND replied=1
sql: SELECT id, name, domain, status, channel FROM firms WHERE id IN (350, 665, 992, 2658) OR domain IN ('pengechurchesha.org.uk','thepropertymanageruk.co.uk','halliwellmarks.co.uk','brinpat.com')
sql: SELECT json_extract(data,'$.channel') ch, json_extract(data,'$.kind') k, substr(json_extract(data,'$.reason'),1,70) r, COUNT(*) n, COUNT(DISTINCT firm_id) firms FROM events WHERE type='send_gate' AND ts >= '2026-12-16 16:38:00' AND json_extract(data,'$.ok')=0 GROUP BY ch, k, r ORDER BY n DESC LIMIT 25
sql: SELECT type, COUNT(*) n, MIN(ts), MAX(ts) FROM events WHERE ts >= '2026-12-16 16:30:00' AND (type IN ('sic_only_recheck','wix_swept','requeue_fixed_auto','form_requeued_fixed','osm_prefetch','job_failed','source_error','check_requeued') OR type LIKE '%requeue%') GROUP BY type ORDER BY n DESC
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type IN ('source_error','job_failed') AND ts >= '2026-12-16 16:30:00' AND (source='osm' OR data LIKE '%osm%') ORDER BY id DESC LIMIT 5
sql: SELECT key, value FROM kv WHERE key LIKE 'job_last:osm%' OR key LIKE 'job_last:%prefetch%'
sql: SELECT f.id, f.name, f.status, f.channel, f.source, c.email, c.verify_status, c.dead FROM firms f LEFT JOIN contacts c ON c.firm_id=f.id WHERE f.id IN (4039, 3959, 143, 243, 335, 367, 500, 4019, 4046) ORDER BY f.id
sql: SELECT firm_id, channel, kind, status, substr(COALESCE(sent_at, created_at),1,16) t FROM messages WHERE firm_id IN (143, 243, 335, 367, 500) ORDER BY firm_id, id
sql: SELECT firm_id, contacted_on, source, replied FROM contact_history WHERE domain IN (SELECT domain FROM firms WHERE id IN (143, 243, 335, 367, 500)) ORDER BY domain
leadbot outreach_mail.send_order --report --n 20
leadbot forms.retry_gate --report

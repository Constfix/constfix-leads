sql: SELECT portal, how, COUNT(*) n FROM firm_portals GROUP BY portal, how ORDER BY n DESC
sql: SELECT p.portal, f.status, COALESCE(f.channel,'-') channel, COUNT(*) n FROM firm_portals p JOIN firms f ON f.id=p.firm_id GROUP BY 1,2,3 ORDER BY n DESC
sql: SELECT found_by, status, COUNT(*) n FROM portal_subs GROUP BY found_by, status ORDER BY found_by, n DESC
sql: SELECT sub, found_by, status, substr(COALESCE(name,title,''),1,40) name, substr(COALESCE(website,''),1,40) web, substr(COALESCE(why,''),1,60) why, first_seen FROM portal_subs ORDER BY first_seen DESC LIMIT 60
sql: SELECT id, ts, json_extract(data,'$.ct') ct, json_extract(data,'$.ct_source') ct_src, json_extract(data,'$.search') search, json_extract(data,'$.new') new, json_extract(data,'$.looked') looked, json_extract(data,'$.added') added, json_extract(data,'$.tagged') tagged, substr(json_extract(data,'$.commoncrawl'),1,120) cc, substr(json_extract(data,'$.cache'),1,80) cache, substr(json_extract(data,'$.warc'),1,80) warc, substr(json_extract(data,'$.jobs'),1,60) jobs, substr(json_extract(data,'$.requeue'),1,40) rq FROM events WHERE type='portal_users' ORDER BY id DESC LIMIT 15
sql: SELECT COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE type='portal_users'
sql: SELECT ts, source, substr(data,1,250) d FROM events WHERE (type IN ('source_error','source_backoff') AND source LIKE 'portal_users%') ORDER BY id DESC LIMIT 15
sql: SELECT key, substr(value,1,120) v FROM kv WHERE key LIKE 'cc_%' AND key NOT LIKE 'cc_warc:%' OR key LIKE 'portal_%day' OR key LIKE 'portal_cache_mtime' OR key LIKE 'portal_search_cursor' OR key LIKE 'ray_inbox:fixflo%' ORDER BY key LIMIT 60
sql: SELECT COUNT(*) n, MIN(value) first, MAX(value) last FROM kv WHERE key LIKE 'cc_warc:%'
sql: SELECT COUNT(*) n FROM kv WHERE key LIKE 'portal_requeued:%'
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type='started' ORDER BY id DESC LIMIT 6
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE type IN ('fixflo_client_backfill','fixflo_client_backfill_error','portal_requeued') GROUP BY type
sql: SELECT p.portal, p.how, f.id, substr(f.name,1,40) name, f.domain, f.status, COALESCE(f.channel,'-') ch, substr(COALESCE(f.reject_reason,''),1,50) rr, p.seen_at FROM firm_portals p JOIN firms f ON f.id=p.firm_id ORDER BY p.seen_at DESC LIMIT 80
sql: SELECT m.channel, m.status, COUNT(DISTINCT m.firm_id) firms FROM messages m JOIN firm_portals p ON p.firm_id=m.firm_id GROUP BY 1,2 ORDER BY firms DESC
sql: SELECT source, COUNT(*) n, SUM(status='verified') v, SUM(status='rejected') r FROM firms WHERE source LIKE 'portal:%' OR source LIKE 'jobs:%' GROUP BY source

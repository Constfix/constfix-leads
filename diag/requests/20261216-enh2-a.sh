version
sql: SELECT portal, how, COUNT(*) n FROM firm_portals GROUP BY portal, how ORDER BY n DESC
sql: SELECT p.portal, substr(p.url,1,90) url, f.status, COALESCE(f.channel,'-') ch FROM firm_portals p JOIN firms f ON f.id=p.firm_id ORDER BY p.portal, p.url
sql: SELECT ts, provider, units, note FROM spend WHERE note LIKE 'portal%' ORDER BY ts DESC LIMIT 10
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:brave:2026-12-1%' ORDER BY key
sql: SELECT ts, source, substr(data,1,160) d FROM events WHERE type='source_error' AND (source LIKE 'portal%' OR source='brave') ORDER BY id DESC LIMIT 10
sql: SELECT id, ts, substr(data,1,400) d FROM events WHERE type='portal_users' ORDER BY id DESC LIMIT 4
sql: SELECT substr(created_at,1,10) day, status, COUNT(*) n FROM messages WHERE channel='email' AND created_at >= datetime('now','-4 days') GROUP BY 1,2 ORDER BY 1,2
sql: SELECT COUNT(DISTINCT f.id) n FROM firms f JOIN firm_portals p ON p.firm_id=f.id WHERE f.status IN ('verified','contacted') AND f.channel='email' AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.channel='email' AND x.status IN ('sent','sending','dry_run','queued'))
sql: SELECT f.id, substr(f.name,1,36) name, f.domain, f.status, f.channel, COALESCE(f.big_blocks,0) bb, (SELECT COUNT(*) FROM contacts c WHERE c.firm_id=f.id) contacts, (SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain) hist, (SELECT group_concat(DISTINCT m.channel||':'||m.status) FROM messages m WHERE m.firm_id=f.id) msgs FROM firms f JOIN firm_portals p ON p.firm_id=f.id WHERE f.status IN ('verified','contacted') ORDER BY f.channel, f.id
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE type LIKE 'big_manager%' OR type LIKE 'portal_user%' GROUP BY type
leadbot finder.portal_users --report --sources
logs leadbot --since 8h --tail 60 --grep email lane|portal|crt.sh|certspotter|commoncrawl

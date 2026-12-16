# IMP6: block-manager supply evidence (new block companies, TPI yield, junk brave names)
sql: SELECT COUNT(*) n, SUM(care_of IS NOT NULL AND care_of!='') with_care, MIN(incorporated) first, MAX(incorporated) last FROM ch_bulk WHERE sic='98000' AND incorporated >= date('now','-21 days')
sql: SELECT name, care_of, postcode, incorporated FROM ch_bulk WHERE sic='98000' AND incorporated >= date('now','-21 days') ORDER BY incorporated DESC LIMIT 25
sql: SELECT type, substr(data,1,200) d, ts FROM events WHERE type='new_companies' ORDER BY id DESC LIMIT 4
sql: SELECT COUNT(*) agents, SUM(new_blocks>0) with_new, SUM(firm_id IS NOT NULL) linked, SUM(state='new') queued FROM ch_agents
sql: SELECT f.status, COUNT(*) n FROM firms f WHERE f.source LIKE 'directory:tpi%' GROUP BY f.status
sql: SELECT source, status, COUNT(*) n FROM firms WHERE source LIKE 'directory%' GROUP BY source, status ORDER BY source
sql: SELECT id, name, domain, status FROM firms WHERE source='brave' ORDER BY id DESC LIMIT 40
leadbot tools.dircheck --source tpi --pages 1 --profiles 0

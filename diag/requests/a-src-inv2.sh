sql: SELECT CASE WHEN source LIKE 'directory:%' THEN source ELSE substr(source,1,instr(source||':',':')-1) END AS s, COUNT(*) n, SUM(status IN ('verified','contacted','replied')) good, SUM(status IN ('verified','contacted','replied') AND (channel='form' OR EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=firms.id AND m.channel='form' AND m.status='sent')) AND COALESCE(form_notes,'') NOT LIKE '%"captcha": true%') forms, SUM(status='rejected') rej, SUM(status IN ('found','checking')) waiting, substr(MIN(created_at),1,10) first, substr(MAX(created_at),1,16) last FROM firms GROUP BY s ORDER BY n DESC LIMIT 80
sql: SELECT CASE WHEN source LIKE 'directory:%' THEN source ELSE substr(source,1,instr(source||':',':')-1) END AS s, COUNT(*) n, SUM(status IN ('verified','contacted','replied')) good, SUM(status IN ('verified','contacted','replied') AND (channel='form' OR EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=firms.id AND m.channel='form' AND m.status='sent')) AND COALESCE(form_notes,'') NOT LIKE '%"captcha": true%') forms, SUM(status='rejected') rej FROM firms WHERE created_at >= datetime('now','-3 days') GROUP BY s ORDER BY n DESC LIMIT 60
sql: SELECT substr(json_extract(value,'$.sources'),1,600) src, json_extract(value,'$.version') v FROM tunables WHERE key='all'
sql: SELECT k, substr(v,1,160) FROM (SELECT key k, value v FROM json_each((SELECT json_extract(value,'$.finder') FROM tunables WHERE key='all'))) ORDER BY k
sql: SELECT type, COUNT(*) n, substr(MAX(ts),1,16) last FROM events WHERE ts >= datetime('now','-2 days') AND (type LIKE '%_run' OR type LIKE 'source_%' OR type LIKE '%measure%') GROUP BY type ORDER BY n DESC LIMIT 60
sql: SELECT source, COUNT(*) n, substr(group_concat(DISTINCT substr(json_extract(data,'$.error'),1,40)),1,200) errs FROM events WHERE type='source_error' AND ts >= datetime('now','-2 days') GROUP BY source ORDER BY n DESC LIMIT 40
sql: SELECT key, substr(value,1,300) FROM kv WHERE key LIKE 'source_runs:2026-12-1%' ORDER BY key DESC LIMIT 3
sql: SELECT sic, state, COUNT(*) n, SUM(site IS NOT NULL) site FROM ch_bulk GROUP BY sic, state ORDER BY sic, state
sql: SELECT segment, substr(firm_type,1,40) ft, COUNT(*) n, SUM(status IN ('verified','contacted','replied')) good FROM firms WHERE segment='operators' OR firm_type LIKE '%school%' OR firm_type LIKE '%care home%' GROUP BY segment, ft ORDER BY n DESC LIMIT 25
sql: SELECT COUNT(*) n, SUM(domain LIKE '%.sch.uk') sch FROM firms WHERE name LIKE '%school%' OR name LIKE '%academy%' OR name LIKE '%college%'
leadbot finder.source_score --report --days 14
leadbot finder.cqc --report
leadbot finder.charities --report
leadbot finder.coops --report
leadbot finder.member_search --report
leadbot finder.licensing --report
leadbot finder.rsh --report
leadbot finder.safeagent --report
leadbot finder.rmc_self --report

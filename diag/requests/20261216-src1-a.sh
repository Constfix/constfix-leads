# SOURCE1 a: baseline - firms found per source (7 days) and what the checker made of them; queue; lookup timings; PRS site policy (read-only)
sql: SELECT source, COUNT(*) found, SUM(status IN ('verified','contacted','replied')) ok, SUM(channel='form') form, SUM(status='rejected') rej, SUM(status IN ('found','checking')) waiting FROM firms WHERE created_at >= datetime('now','-7 days') GROUP BY source ORDER BY found DESC LIMIT 40
sql: SELECT strftime('%m-%d %H', created_at) h, COUNT(*) n, SUM(channel='form') form FROM firms WHERE created_at >= datetime('now','-30 hours') GROUP BY h ORDER BY h
sql: SELECT status, COUNT(*) n FROM firms GROUP BY status ORDER BY n DESC
sql: SELECT type, ts, substr(data,1,330) d FROM events WHERE type IN ('safeagent_run','safeagent_crawl','rsh_run','ico_run','ch_run','directory_run','discovery_run') AND ts >= datetime('now','-4 hours') ORDER BY id DESC LIMIT 30
sql: SELECT json_extract(value,'$.version') v, json_extract(value,'$.finder.guess_workers') gw, json_extract(value,'$.finder.guess_workers_topup') gwt, json_extract(value,'$.finder.safeagent') sa, json_extract(value,'$.finder.directory_pages_per_day') dpd FROM tunables WHERE key='all'
leadbot finder.safeagent --report
leadbot tools.sitepolicy --source prs --sitemaps 8
nproc
stats

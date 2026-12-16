# r1-sources-1: per-source yield, last 3 days and all time
sql: SELECT CASE WHEN instr(source,':')>0 THEN substr(source,1,instr(source,':')-1)||':'||substr(source,instr(source,':')+1,12) ELSE source END AS src, count(*) n, sum(status IN ('verified','contacted','replied')) ok, sum(channel='form') form, sum(status='rejected') rej FROM firms WHERE created_at >= datetime('now','-3 days') GROUP BY src ORDER BY form DESC LIMIT 40
sql: SELECT CASE WHEN instr(source,':')>0 THEN substr(source,1,instr(source,':')-1)||':'||substr(source,instr(source,':')+1,12) ELSE source END AS src, count(*) n, sum(channel='form') form, min(created_at) first FROM firms GROUP BY src ORDER BY n DESC LIMIT 40
sql: SELECT reject_reason, count(*) FROM firms WHERE created_at >= datetime('now','-3 days') AND status='rejected' GROUP BY reject_reason ORDER BY 2 DESC LIMIT 20
leadbot finder.source_score --report --days 7
leadbot finder.quota --report --days 3
leadbot supply --report

# r1-sources-2: built-but-thin sources + unchecked directory configs
leadbot finder.rsh --report
leadbot finder.ico --report
leadbot finder.safeagent --report
leadbot finder.new_blocks --report
leadbot tools.dircheck --source ukala --calls
leadbot tools.sitepolicy --source 020 --sitemaps 3
leadbot tools.dircheck --source 020 --pages 1 --profiles 0 --anchors
sql: SELECT source, count(*) n, sum(status IN ('verified','contacted','replied')) ok, sum(channel='form') form FROM firms WHERE source LIKE 'directory:tpo%' AND created_at >= datetime('now','-1 days') GROUP BY source
sql: SELECT name, count(*) FROM sqlite_master WHERE type='table' AND (name LIKE '%dir%' OR name LIKE '%seen%' OR name LIKE 'kv%') GROUP BY name
sql: SELECT k, substr(v,1,200) FROM kv WHERE k LIKE 'directory_pages%' OR k LIKE 'dirpages%' OR k LIKE 'dir_budget%' LIMIT 10
sql: SELECT keyword, count(*) n, sum(channel='form') form FROM firms WHERE source='directory:rics' GROUP BY substr(keyword,1,20) LIMIT 10

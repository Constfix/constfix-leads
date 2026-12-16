# r1-sources-2: built-but-thin sources + unchecked directory configs
leadbot finder.rsh --report
leadbot finder.ico --report
leadbot finder.safeagent --report
leadbot finder.new_blocks --report
leadbot finder.rmc_self --report
leadbot tools.dircheck --source ukala --calls
leadbot tools.sitepolicy --source 020 --sitemaps 3
leadbot tools.dircheck --source 020 --pages 1 --profiles 0 --anchors
sql: SELECT source, count(*) n, sum(status IN ('verified','contacted','replied')) ok, sum(channel='form') form FROM firms WHERE source LIKE 'directory:tpo%' AND created_at >= datetime('now','-1 days') GROUP BY source
sql: SELECT name, count(*) FROM sqlite_master WHERE type='table' AND (name LIKE '%dir%' OR name LIKE '%seen%' OR name LIKE 'kv%') GROUP BY name

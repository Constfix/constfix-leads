leadbot finder.sub_count --summary
leadbot checker.subcontract --report --days 3
leadbot checker.area --report --days 3
leadbot finder.ico --report
leadbot finder.cqc --report
leadbot finder.charities --report
leadbot finder.coops --report
leadbot finder.rsh --report
leadbot finder.rmc_self --report
leadbot finder.member_search --report
leadbot finder.rewatch --report
leadbot forms.refind --report
leadbot finder.quota --report --days 3
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%2026-12-1%' ORDER BY key DESC LIMIT 30

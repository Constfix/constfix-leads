# BUG1 supply (2): live read-only checks of directories with unread public pages (robots.txt, honest user agent, per-host delay; nothing stored)
leadbot tools.dircheck --source rics --pages 1 --profiles 12
leadbot tools.dircheck --source arhm --pages 1 --profiles 8
leadbot tools.dircheck --source atac --pages 1 --profiles 5
leadbot tools.dircheck --source ukala --calls
leadbot tools.dircheck --source safeagent --calls
sql: SELECT e.ts, substr(e.data,1,200) d FROM events e WHERE e.type='directory_structure' ORDER BY e.id DESC LIMIT 8

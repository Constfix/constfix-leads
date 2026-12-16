# REVIEW1 r7/r8: any stored URL on the TPO / RICS hosts that a job could re-fetch
sql: SELECT 'firms' t, COUNT(*) n FROM firms WHERE website LIKE '%tpos.co.uk%' OR website LIKE '%ricsfirms.com%' OR form_url LIKE '%tpos.co.uk%' OR form_url LIKE '%ricsfirms.com%' UNION ALL SELECT 'contacts', COUNT(*) FROM contacts WHERE source_url LIKE '%tpos.co.uk%' OR source_url LIKE '%ricsfirms.com%'
sql: SELECT source, status, COUNT(*) n FROM keywords WHERE source IN ('directory:tpo','directory:rics') GROUP BY 1,2
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE ts >= '2026-12-16 19:00' AND (source IN ('directory:tpo','directory:rics') OR data LIKE '%tpos.co.uk%' OR data LIKE '%ricsfirms.com%') GROUP BY 1

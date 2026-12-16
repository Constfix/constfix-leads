sql: SELECT sqlite_version() AS v, (SELECT COUNT(*) FROM contact_history) AS ch_rows, (SELECT COUNT(*) FROM sqlite_stat1 WHERE tbl='contact_history') AS stat_rows
sql: EXPLAIN QUERY PLAN SELECT * FROM contact_history WHERE domain IN ('x.co.uk') UNION SELECT * FROM contact_history WHERE name_key IN ('acme') UNION SELECT * FROM contact_history WHERE name_key2 IN ('acme') ORDER BY id
sql: SELECT tbl, idx, stat FROM sqlite_stat1 WHERE tbl IN ('contact_history','messages','firms','replies','events') ORDER BY tbl, idx

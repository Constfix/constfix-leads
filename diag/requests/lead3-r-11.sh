leadbot finder.guess_sample --sic 68310 --n 50 --seed 2
leadbot finder.guess_sample --sic 68209 --n 50 --seed 1
leadbot finder.guess_sample --sic 68310 --n 50 --seed 3
leadbot finder.guess_sample --sic 68209 --n 50 --seed 2
sql: SELECT ts, data FROM events WHERE type IN ('brave_names_from_site','claude_search_error','claude_search_cap') ORDER BY id DESC LIMIT 5
sql: SELECT status, COUNT(*) FROM firms WHERE source='claude_ws' GROUP BY 1
sql: SELECT type, COUNT(*) FROM events WHERE type IN ('renamed','name_recheck') AND ts >= '2026-12-16 17:15' GROUP BY 1

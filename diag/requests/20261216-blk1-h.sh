# BLOCK1: size of the residents' block company pool (read-only)
sql: SELECT COUNT(*) AS slices, SUM(query LIKE 'sic:98000 London ~%') AS london_year_slices FROM keywords WHERE source='companies_house' AND query LIKE 'sic:98000 %'
leadbot finder.ch_names --kw 4391

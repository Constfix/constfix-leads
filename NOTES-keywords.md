# KEYWORDS (wip/keywords) - notes (17 Dec)
- Task: evidence (diag kw-ev1, kw-ev2), research segments, bigger keyword bank for claude_search + brave, dedupe vs runs.
- Found: claude_search TYPES = 12 types x (44 towns + 33 boroughs) = 924 pairs; at 350 runs/day it is used up in ~2.6 days;
  then only 30-day reruns. Brave: seed_keywords x areas (+ LONDON_DISTRICTS for core 'manag' templates), ~33 free/day.
- Runs recorded: claude_ws_runs (keyword_id -> keywords.query 'type in area', source claude_ws); brave: keywords.runs/last_run.
- 826421d claude_search: bank (46 types x 450 places), measured-yield tiers, 7-day per-band type skip, norm_key dedupe,
  gate goes on at once at threshold, 6 runs/tick. a51a90a Brave: bank rows + template factors in keywords.pick.
- Brave usage (kw-ev4): month started 15 Dec, 157 used; share = (1000-118)/15 = 58/day paced in 6 blocks -> fully used.
  More = paid ($5/1000): /budget + tunables finder.brave_per_day (OPEN DECISION).
- CI cannot run (GitHub billing). Local: /tmp/b1shim/httpx patched (json body, TimeoutException kw) so MockTransport tests
  run; never use git stash here (shared stash list - a pop applied another agent's stash; reset, their stash kept).

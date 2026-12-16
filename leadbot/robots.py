"""robots.txt read the way RFC 9309 (and the big crawlers) read it (ENH2, 16 Dec).

Why: the bot runs on Python 3.12 (Playwright 'noble' image), whose urllib.robotparser ignores '*' and '$' in rules
and takes the FIRST matching rule. 'Disallow: /*?searchQuery=' was read as a literal path that no URL starts with, so
every search URL counted as allowed (checked: Python 3.12.3 can_fetch(...'/find-an-expert.html?searchQuery=x') ->
True). Same interface as robotparser (parse / can_fetch), so callers swap one class:
  - groups: the lines after one or more 'User-agent:' lines; ours = every group whose agent token is in our product
    token ('ConstFixLeadBot'), else every '*' group (their rules combined);
  - '*' matches any characters, a final '$' anchors the end, matching starts at the path's start;
  - path = path + ';params' + '?query' ('/' when empty), percent-escapes compared decoded;
  - the LONGEST matching rule wins; on a tie Allow wins; no match = allowed; '/robots.txt' is always allowed;
  - an empty 'Disallow:' allows everything (no rule).
"""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import unquote, urlparse


@lru_cache(maxsize=4096)
def _pattern(rule: str) -> re.Pattern:
    end = rule.endswith("$")
    body = rule[:-1] if end else rule
    rx = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(rx + ("$" if end else ""), re.DOTALL)


def _norm(s: str) -> str:
    return unquote(s or "")


class Robots:
    def __init__(self) -> None:
        self.groups: list[tuple[list[str], list[tuple[bool, str]]]] = []

    def parse(self, lines) -> None:
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in lines:
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, _, val = line.partition(":")
            key, val = key.strip().lower(), val.strip()
            if key in ("user-agent", "useragent"):
                if in_rules:                                     # a new group starts
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(val.lower())
            elif key in ("allow", "disallow"):
                if not agents:
                    continue                                     # a rule before any user-agent line
                in_rules = True
                if val:
                    rules.append((key == "allow", _norm(val)))
        if agents:
            groups.append((agents, rules))
        self.groups = groups

    def _rules_for(self, useragent: str) -> list[tuple[bool, str]]:
        token = (useragent or "").split("/")[0].strip().lower()
        mine = [r for agents, rules in self.groups for r in rules
                if any(a != "*" and a and a in token for a in agents)]
        if mine or any(any(a != "*" and a and a in token for a in agents) for agents, _ in self.groups):
            return mine
        return [r for agents, rules in self.groups for r in rules if "*" in agents]

    def can_fetch(self, useragent: str, url: str) -> bool:
        p = urlparse(url)
        path = _norm(p.path or "/") + (";" + _norm(p.params) if p.params else "") + ("?" + _norm(p.query) if p.query
                                                                                        else "")
        if path == "/robots.txt":
            return True
        best: tuple[int, bool] | None = None
        for allow, rule in self._rules_for(useragent):
            if _pattern(rule).match(path):
                cand = (len(rule), allow)
                if best is None or cand[0] > best[0] or (cand[0] == best[0] and allow):
                    best = cand
        return True if best is None else best[1]

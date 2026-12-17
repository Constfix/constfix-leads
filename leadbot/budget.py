"""Paid-data budget. Hard monthly cap; Ray can change it with /budget (never above limits.budget.hard_ceiling_usd).

Free allowances are tracked so the bot uses them first:
- places:  1,000 Text Search Enterprise requests free per month, then $35 / 1,000
- brave:   $5 monthly credit (~1,000 queries), then $5 / 1,000
- millionverifier: prepaid packs (~$39 / 10,000); we log $0.0039 per check
- hunter:  subscription ($49/month) logged once per month when active
- mojeek:  Business plan £3 / 1,000 queries (~$3.80; no monthly free allowance) - OFF unless Ray signs up and the
           monthly budget allows it (finder/mojeek.py)
"""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

PRICES = {
    "places": {"free_per_month": 1000, "usd_per_unit": 35 / 1000},
    "brave": {"free_per_month": 1000, "usd_per_unit": 5 / 1000},
    "mojeek": {"free_per_month": 0, "usd_per_unit": 3.8 / 1000},   # B4: Business plan £3 / 1,000 (storage rights)
    "millionverifier": {"free_per_month": 0, "usd_per_unit": 39 / 10000},
    "hunter": {"free_per_month": 0, "usd_per_unit": 0.0},   # subscription, logged separately
}


PACE_BLOCKS = {"brave": 6}         # LEAD3: free share spread over the day (see Budget.paced_share)
# spend lines with their own monthly cap, never paid-data spend (review B6: ONE list - LEAD3's claude_search
# 'anthropic_ws', CONV1's AI opening line 'anthropic_lines', BLOCKB's claude_sites 'anthropic_ws_sites'; a cent there
# must never stop Brave's free share while budget.default_monthly_usd is 0). Used by spent_usd and the dashboard.
# DEEPGRAM-STT 17 Dec: the AI calls' hosted hearing (ElevenLabs Scribe / Deepgram) has its own monthly cap (limits
# voice.stt_monthly_cap_gbp), so it never eats the paid-data budget
OWN_LINES = ("anthropic_ws", "anthropic_lines", "anthropic_ws_sites", "deepgram", "scribe",
             "llm_robot")                        # LOOPBACK-SCALE: robot test calls' model spend (own daily cap)


class Budget:
    def __init__(self, db, limits):
        self.db = db
        self.limits = limits

    def month_start(self) -> str:
        return self._now().strftime("%Y-%m-01 00:00:00")

    @property
    def cap_usd(self) -> float:
        default = float(self.limits.get("budget", "default_monthly_usd", default=100))
        ceiling = float(self.limits.get("budget", "hard_ceiling_usd", default=default))
        override = self.db.kv_get("budget_override_usd")
        cap = float(override) if override else default
        return min(cap, ceiling)

    def spent_usd(self, provider: str | None = None) -> float:
        if provider:
            return float(self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE ts>=? AND provider=?",
                                        (self.month_start(), provider), 0.0))
        # the checker AI ('llm') and OWN_LINES (claude_search, the AI opening line, the Claude website finder) have
        # their own caps: not paid-data spend
        return float(self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE ts>=? AND provider NOT IN ('llm', "
                                    + ",".join(f"'{p}'" for p in OWN_LINES) + ")", (self.month_start(),), 0.0))

    def units_used(self, provider: str) -> int:
        return int(self.db.scalar("SELECT SUM(units) FROM spend WHERE ts>=? AND provider=?",
                                  (self.month_start(), provider), 0))

    def cost_of(self, provider: str, units: int) -> float:
        p = PRICES[provider]
        used = self.units_used(provider)
        free_left = max(0, p["free_per_month"] - used)
        billable = max(0, units - free_left)
        return billable * p["usd_per_unit"]

    def units_today(self, provider: str) -> int:
        day = self._now().strftime("%Y-%m-%d 00:00:00")
        return int(self.db.scalar("SELECT SUM(units) FROM spend WHERE ts>=? AND provider=?", (day, provider), 0))

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    def free_share_today(self, provider: str) -> int:
        """Free mode: the free allowance left at the start of today, spread over the days left this month
        (today included), so it lasts the whole month and unused days roll on. UTC days, like the spend log."""
        now = self._now()
        days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
        left_at_start = max(0, PRICES[provider]["free_per_month"] - self.units_used(provider) + self.units_today(provider))
        return max(1, left_at_start // days_left) if left_at_start else 0

    def paced_share(self, provider: str) -> int:
        """LEAD3 16 Dec (research R1 round 6): the free share is spread over the UTC day in PACE_BLOCKS blocks (6 =
        a sixth more every 4 hours). Live, all ~58 Brave units went between 00:00 and 01:00 UTC, before the day's new
        Companies House / ICO firms existed to look up. limits budget.<provider>_pace_blocks (0 = no pacing)."""
        share = self.free_share_today(provider)
        try:
            blocks = int(self.limits.get("budget", f"{provider}_pace_blocks", default=PACE_BLOCKS.get(provider, 0)))
        except (TypeError, ValueError):
            blocks = PACE_BLOCKS.get(provider, 0)
        if blocks <= 1 or share <= 0:
            return share
        now = self._now()
        block = min(blocks - 1, (now.hour * 60 + now.minute) * blocks // (24 * 60))
        return min(share, -(-share * (block + 1) // blocks))

    def can_spend(self, provider: str, units: int = 1) -> bool:
        cost = self.cost_of(provider, units)
        if cost == 0 and PRICES[provider]["free_per_month"] and self.cap_usd <= 0:
            if self.units_today(provider) + units > self.paced_share(provider):
                return False
        return self.spent_usd() + cost <= self.cap_usd

    def record(self, provider: str, units: int = 1, note: str = "") -> float:
        cost = self.cost_of(provider, units)
        self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?,?,?,?)",
                        (provider, units, cost, note))
        return cost

    def set_cap(self, usd: float) -> float:
        ceiling = float(self.limits.get("budget", "hard_ceiling_usd", default=100))
        usd = max(0.0, min(float(usd), ceiling))
        self.db.kv_set("budget_override_usd", str(usd))
        self.db.log_event("budget_set", data={"usd": usd})
        return usd

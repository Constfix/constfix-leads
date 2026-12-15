"""Paid-data budget. Hard monthly cap; Ray can change it with /budget (never above limits.budget.hard_ceiling_usd).

Free allowances are tracked so the bot uses them first:
- places:  1,000 Text Search Enterprise requests free per month, then $35 / 1,000
- brave:   $5 monthly credit (~1,000 queries), then $5 / 1,000
- millionverifier: prepaid packs (~$39 / 10,000); we log $0.0039 per check
- hunter:  subscription ($49/month) logged once per month when active
"""
from __future__ import annotations

from datetime import datetime, timezone

PRICES = {
    "places": {"free_per_month": 1000, "usd_per_unit": 35 / 1000},
    "brave": {"free_per_month": 1000, "usd_per_unit": 5 / 1000},
    "millionverifier": {"free_per_month": 0, "usd_per_unit": 39 / 10000},
    "hunter": {"free_per_month": 0, "usd_per_unit": 0.0},   # subscription, logged separately
}


class Budget:
    def __init__(self, db, limits):
        self.db = db
        self.limits = limits

    def month_start(self) -> str:
        now = datetime.now(timezone.utc)
        return now.strftime("%Y-%m-01 00:00:00")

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
        return float(self.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE ts>=? AND provider!='llm'",
                                    (self.month_start(),), 0.0))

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
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00")
        return int(self.db.scalar("SELECT SUM(units) FROM spend WHERE ts>=? AND provider=?", (day, provider), 0))

    def can_spend(self, provider: str, units: int = 1) -> bool:
        cost = self.cost_of(provider, units)
        if cost == 0 and PRICES[provider]["free_per_month"] and self.cap_usd <= 0:
            # Free mode: spread the free allowance over the month (about 1/30 a day, unused days roll on).
            p = PRICES[provider]
            now = datetime.now(timezone.utc)
            days_left = max(1, 31 - now.day)
            daily = max(1, (p["free_per_month"] - self.units_used(provider) + self.units_today(provider)) // days_left)
            if self.units_today(provider) + units > daily:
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

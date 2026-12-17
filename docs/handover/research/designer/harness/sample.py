"""Sample data for screenshots only (fictional firms, no real names / numbers)."""
D = {
 "meta": {"dry_run": False, "generated": "Thu 17 Dec 13:40", "paused": False, "forms_paused": False, "emails_paused": False},
 "today": {"forms": {"new": 301, "rotation": 111, "total": 455, "accepted": 412, "target": 1000, "cap": 1000, "failed": 38, "halved": False},
           "emails": {"sent": 14, "cap": 20}, "replies": {"total": 6, "by_type": [{"type": "Interested", "n": 2}, {"type": "Question", "n": 2}, {"type": "Asked for documents", "n": 1}, {"type": "Approved us", "n": 1}]},
           "approvals": 1, "stops": 2, "complaints": 0},
 "forms_by_day": [{"day": f"{d:02d} Dec", "dow": w, "new": n, "rotation": r} for d, w, n, r in
                  [(4,"Th",120,0),(5,"Fr",160,10),(6,"Sa",140,12),(7,"Su",150,20),(8,"Mo",190,30),(9,"Tu",210,40),(10,"We",220,46),(11,"Th",230,51),(12,"Fr",240,60),(13,"Sa",200,55),(14,"Su",190,60),(15,"Mo",196,60),(16,"Tu",212,85),(17,"We",301,111)]],
 "timeline": {"hours": [{"h": f"{h:02d}", "forms": f, "emails": e, "now": h == 13} for h, f, e in
              [(0,18,0),(1,16,0),(2,14,0),(3,15,0),(4,17,0),(5,19,0),(6,20,0),(7,24,0),(8,38,4),(9,41,5),(10,44,3),(11,47,2),(12,52,0),(13,47,0)]],
              "need_per_hour": 41.7, "target": 1000, "end": "midnight", "done": 412, "sent": 455, "expected_now": 563, "ahead": -151},
 "forms": {"target": 1000, "normal_target": 1000, "halved": False, "tried": 503, "counts": "accepted", "sent": 412, "confirmed": 412,
           "by_email": 37, "tracking": {"sent": 455, "accepted": 412, "accept_by": {"server": 188, "email": 37, "redirect": 101, "page_text": 86},
           "ack": {"expected": 120, "received_when_expected": 71, "received": 80, "waiting": 30, "delivery_failed": 3}},
           "unconfirmed": 43, "failed": 21, "failed_theirs": 17, "failed_all": 38, "dry_run": 0, "done": 412, "last_hour": 47, "per_hour": 34.3,
           "projected": 787, "window": "open", "end_label": "midnight", "captcha_skipped": 212, "forms_found": 780, "no_captcha_rate": 72.8,
           "recent": [{"id": 9001 + i, "when": f"17 Dec 13:{39 - 2 * i:02d}", "firm": n, "site": f"https://{d}/", "kind": k, "state": s, "proof": True,
                       "tone": "good" if s == "sent" else "warn", "caption": c, "icon": "✅" if s == "sent" else "🟡"}
                      for i, (n, d, k, s, c) in enumerate([
                        ("Northgate Block Management Ltd", "northgate-bm.example", "new", "sent", "Their form server said it went in"),
                        ("Hollis & Pryce Lettings", "hollispryce.example", "rotation", "sent", "Thank-you page"),
                        ("Camden Row Estates", "camdenrow.example", "new", "unconfirmed", "Send pressed, the site said nothing"),
                        ("Riverside Property Management", "riverside-pm.example", "new", "sent", "Thank-you wording on the page"),
                        ("Elmfield Residential", "elmfield.example", "rotation", "sent", "They emailed us back")])]},
 "health": {"jobs": [{"job": j, "mins_ago": m} for j, m in [("send", 1), ("replies", 3), ("placement", 40), ("discovery", 6), ("check", 2), ("forms", 0)]],
            "failed_24h": 2, "failures": [], "disk_used_pct": 41, "db_mb": 212, "disk_free_gb": 38, "version": {"version": "0846", "deployed": "Thu 17 Dec 04:52 UK"}},
 "warm": {"total": 9, "urgent": 2, "won_this_week": 1,
          "stages": [{"stage": "waiting_on_us", "label": "Waiting on us", "n": 2}, {"stage": "talking", "label": "Talking", "n": 4}, {"stage": "onboarding", "label": "Onboarding", "n": 2}, {"stage": "approved", "label": "Approved us", "n": 1}],
          "oldest_on_us": {"firm": "Hollis & Pryce Lettings", "wait": "1 working day"},
          "actions": [{"firm": "Hollis & Pryce Lettings", "stage": "Asked for documents", "wait": "waiting on us 1 working day", "next": "Send insurance + RAMS from the Reply kit", "urgent": True, "waiting_on": "us"},
                      {"firm": "Northgate Block Management Ltd", "stage": "Interested", "wait": "waiting on us 3 working h", "next": "Reply with availability for a site visit", "urgent": True, "waiting_on": "us"},
                      {"firm": "Elmfield Residential", "stage": "Onboarding", "wait": "waiting on them 2 working days", "next": "Supplier form sent: wait for their approval", "urgent": False, "waiting_on": "them"}]},
 "tenders": {"tenders_open": 3, "closing_this_week": [{"title": "Responsive repairs framework, North London housing", "url": "https://tenders.example/1", "deadline": "Mon 21 Dec", "days_left": 4}],
             "no_deadline": 1, "tenders": [{"title": "Void property works", "url": "https://tenders.example/2", "deadline": "", "days_left": None}], "portals_open": 2,
             "portals": [{"title": "Register: London Tenders Portal", "url": "https://portal.example/", "paid": False, "note": "Free.", "key": "ltp", "sheet": "ConstFix Ltd\nRepairs and maintenance"}],
             "done_30d": {"tenders": 0, "portals": 1}},
 "registrations": {"profile_left": [], "profile_total": 24, "counts": {"sent": 5, "unconfirmed": 1, "waiting_ray": 2, "prepared": 0, "found": 4},
                   "waiting": [{"id": 31, "firm": "Elmfield Residential", "why": "Supplier form needs your signature", "url": "https://elmfield.example/suppliers", "left": ["Signature"], "kind": "supplier"}],
                   "sent": [{"firm": "Riverside Property Management", "when": "2026-12-16", "confirmed": True}]},
 "byhand": {"items": [], "waiting": 0, "cap": 10},
 "blockers": {"rows": [{"cat": "captcha", "label": "Has a CAPTCHA", "hint": "skipped: the bot never solves one", "day": 212, "week": 1390}], "fixed": [], "skipped": [], "attempted_day": 503, "attempted_week": 3120},
 "leads": {"replies": [{"firm": "Northgate Block Management Ltd", "type": "Interested", "text": "Thanks for getting in touch, could you send over your insurance and some availability next week?", "when": "17 Dec 11:02", "handled": False},
                       {"firm": "Hollis & Pryce Lettings", "type": "Asked for documents", "text": "Please send RAMS and public liability certificate.", "when": "16 Dec 16:40", "handled": False}],
           "queue": [], "queue_counts": {}},
 "messages": {"groups": [], "min_sends": 30},
 "changelog": {"entries": [{"title": "Sarah hears callers with ElevenLabs Scribe v2 Realtime", "when": "Thu 17 Dec 12:58 UK", "text": "Whisper fallback, £10/month cap.", "area": "dashboard", "group": "today", "date": "2026-12-17"}], "since_yesterday": 1},
 "costs": {"brave_used": 1200, "brave_free": 2000, "brave_left": 800, "brave_today": 61, "ai_usd": 3.12, "ai_cap_usd": 5, "paid_usd": 0, "paid_cap_usd": 0},
 "pipeline": {"by_status": {"found": 220, "checking": 12, "verified": 940, "contacted": 5210, "replied": 41, "approved": 6, "rejected": 3900, "dnc": 88}, "ready_forms": 73, "ready_email": 939, "found_today": 410, "reject_reasons": [], "sources_7d": []},
 "rotation": {"days": 14, "due_today": 120, "due_tomorrow": 98, "sent_today": 111, "waiting": 2300, "crossed_off": {"approved": 6, "dnc": 88, "replied": 41}, "past_forms": {"imported": 800, "checked": 800}},
 "success": {"7d": {"channels": {}, "segments": []}, "30d": {"channels": {}, "segments": []}, "subjects": []},
 "quality": {"7d": {"sources": [], "segments": []}, "30d": {"sources": [], "segments": []}, "best": [], "source_notes": {}},
 "deliverability": {"checked": None, "inbox_14d": 0, "spam_14d": 0, "days": []},
 "spam": {"mailboxes": [], "tests": []},
}
FEED = [("13:39", "✅", "Form accepted: Northgate Block Management Ltd", "Their form server said it went in"),
        ("13:37", "✅", "Form accepted: Hollis & Pryce Lettings", "2-week rotation · thank-you page"),
        ("13:35", "🟡", "Form sent, no thank-you: Camden Row Estates", "Send pressed, the site said nothing"),
        ("13:31", "💬", "Reply: Northgate Block Management Ltd", "Interested"),
        ("13:30", "✅", "Form accepted: Riverside Property Management", "Thank-you wording on the page"),
        ("13:28", "🔎", "Checked OK: Marlowe Estates Ltd", "Letting agent · NW3"),
        ("13:26", "✅", "Form accepted: Elmfield Residential", "They emailed us back"),
        ("13:22", "✉️", "Email sent: Kingsway Residential", "sales@ · first email"),
        ("13:20", "✅", "Form accepted: Ashby Lane Lettings", "Thank-you page"),
        ("13:18", "🧱", "Firewall turned the bot away: Oakview Homes", "not tried again")]
LV = {"counters": {"forms": 455, "forms_target": 1000, "forms_halved": False, "forms_confirmed": 412, "forms_tried": 503, "forms_unconfirmed": 43, "forms_failed": 38,
                   "emails": 14, "emails_cap": 20, "window_open": True, "window": "08:00–17:30", "dry_run": False, "big_managers_email": 12, "portal_users_email": 30,
                   "email_window": "08:00–12:00", "email_window_open": False, "email_days": "on weekdays", "forms_open": True, "forms_window": "round the clock"},
      "generated": "13:40:12", "items": [{"time": t, "icon": i, "text": x, "sub": s, "site": "", "grey": False} for t, i, x, s in FEED]}
def _it(id_, label, kind, value, text, lo=None, hi=None, unit="", help_="", choices=None):
    d = {"id": id_, "label": label, "kind": kind, "value": value, "text": text, "lo": lo, "hi": hi, "unit": unit, "help": help_, "overridden": False}
    if choices: d["choices"] = choices
    return d
SETTINGS = {"groups": [
  {"name": "Sending", "items": [_it("paused", "Whole bot", "flag", False, "running"), _it("forms_paused", "Contact forms", "flag", False, "running"), _it("emails_paused", "Cold emails", "flag", False, "running")]},
  {"name": "Forms", "items": [_it("forms_target", "Daily form target", "int", 1000, "1000", 10, 3000, "accepted forms a day", "Counts only forms the site accepted."),
                              _it("forms_attempts", "Attempts ceiling", "int", 2000, "2000", 10, 6000, "Send clicks a day"),
                              _it("forms_workers", "Forms side by side", "int", 6, "6", 1, 8, "browsers")]},
  {"name": "AI", "items": [_it("ai_cap", "AI monthly cap", "money", 5, "$5.00", 1, 50, "$")]},
  {"name": "Notifications", "items": [_it("n_reply", "A person replied", "choice", "ping", "Ping", choices=[["ping", "Ping"], ["silent", "Silent"], ["app", "App only"]]),
                                      _it("n_morning", "Morning digest (yesterday + your decisions)", "choice", "ping", "Ping", choices=[["ping", "Ping"], ["silent", "Silent"], ["app", "App only"]])]}],
  "locked": [{"title": "No CAPTCHA solving", "text": "CAPTCHA forms are skipped.", "on": True}, {"title": "Corporate subscribers only", "text": "PECR: never private persons.", "on": True}],
  "log": [{"id": 7, "ts": "2026-12-16 05:40:00", "key": "forms_target", "label": "Daily form target", "old": "500", "new": "1000", "by": "Ray", "note": "", "undone": False, "can_undo": True}],
  "secrets": "Passwords, API keys and mailbox logins stay on the separate settings page.", "app_address": True}
VOICE = {"rows": [{"id": 1, "number": "+44 20 •••• ••12", "company": "Test line (yours)", "who": "you", "what": "", "line": "landline", "state": "ok", "company_line": False, "test": True, "attempts": 0, "last_outcome": "", "team_briefed": False, "team_briefed_date": "", "team_briefed_source": ""},
                  {"id": 2, "number": "+44 20 •••• ••47", "company": "Northgate Block Management Ltd", "who": "maintenance coordinator", "what": "block management", "line": "landline", "state": "ok", "company_line": False, "test": False, "attempts": 0, "last_outcome": "", "team_briefed": True, "team_briefed_date": "2026-12-16", "team_briefed_source": "list"}],
         "counts": {"ok": 150, "held": 9}, "source": "ray_list", "why_off": "test calls only (no consent list calls until you switch them on)", "report": "AI calls ...",
         "keys": [{"key": "SIP_SERVER", "label": "AI calls: SIP server", "help": "", "set": True, "input": "text", "generate": False},
                  {"key": "SIP_PASSWORD", "label": "AI calls: SIP password", "help": "", "set": True, "input": "password", "generate": False},
                  {"key": "VOICE_TEST_NUMBER", "label": "AI calls: your test number", "help": "Your own phone.", "set": True, "input": "text", "generate": False, "ends": "512"}],
         "calls": {"today": 3, "today_talked": 1, "recent": [{"when": "17 Dec 12:41", "test": True, "outcome": "talked", "duration_s": 74, "company": "Test line (yours)"},
                                                             {"when": "17 Dec 12:30", "test": True, "outcome": "no_answer", "duration_s": 0, "company": "Test line (yours)"}]}}
INBOX = {"items": [{"id": 51, "kind": "morning", "title": "☀️ Morning digest: 297 accepted forms yesterday", "body": "Yesterday ...", "ts": "2026-12-17 05:00:00", "buttons": [], "done": False, "done_note": ""},
                   {"id": 50, "kind": "reply", "title": "Northgate Block Management Ltd replied: Interested", "body": "...", "ts": "2026-12-17 11:02:00", "buttons": [], "done": False, "done_note": ""},
                   {"id": 49, "kind": "pulse", "title": "⏱ Pulse 12:00: 365 accepted", "body": "...", "ts": "2026-12-17 12:00:00", "buttons": [], "done": True, "done_note": "seen"}]}
DECISIONS = {"open": 7, "items": [
  {"id": "surveyors", "text": "Surveyors: keep contacting building / home-buyer surveyors, or drop them? (rule built, OFF)", "answer": "", "at": ""},
  {"id": "email_pace", "text": "Email pace: raise sales@ to the 80-a-weekday plan once the mailbox looks healthy?", "answer": "", "at": ""},
  {"id": "quote_forms", "text": "Quote-only forms: when a firm's only form is a quote request asking for job details - skip it (now) or use it?", "answer": "later", "at": "2026-12-17T08:10:00Z"},
  {"id": "ico_searches", "text": "ICO searches: cut ICO to 400 Companies House searches per backlog run so more of the 8,000 daily allowance goes to sources that turn into forms? (ready, not released)", "answer": "", "at": ""}]}

TAGS = [["interested", "Interested"], ["call_back", "Call back"], ["not_interested", "Not interested"],
        ["wrong_person", "Wrong person"], ["no_answer", "No answer"], ["cut_off", "Cut off"]]
_REC = [(41, "17 Dec 16:41", "Northgate Block Management Ltd", 96, "interested", "", False),
        (40, "17 Dec 16:30", "Hollis & Pryce Lettings", 51, "call_back", "", False),
        (39, "17 Dec 16:12", "Camden Row Estates", 38, "wrong_person", "", False),
        (38, "17 Dec 15:55", "Riverside Property Management", 0, "no_answer", "", False),
        (37, "17 Dec 15:40", "Elmfield Residential", 44, "not_interested", "", False),
        (36, "17 Dec 15:21", "Marlowe Estates Ltd", 12, "cut_off", "call_back", False),
        (35, "17 Dec 14:58", "Kingsway Residential", 70, "interested", "", False),
        (34, "17 Dec 12:41", "Test line (yours)", 74, "interested", "", True)]
VOICE["calls"] = {"today": 8, "today_talked": 6, "tags": TAGS,
                  "today_tags": {"interested": 3, "call_back": 2, "not_interested": 1, "wrong_person": 1, "no_answer": 1, "cut_off": 0},
                  "recent": [{"id": i, "when": w, "company": c, "duration_s": d, "tag": (rt or t),
                              "tag_label": dict(TAGS)[rt or t], "auto_tag": t, "ray_tag": rt, "test": te, "outcome": "talked", "words": "Talked"}
                             for i, w, c, d, t, rt, te in _REC]}

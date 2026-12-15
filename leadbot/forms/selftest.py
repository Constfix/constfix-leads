"""Controlled end-to-end test of the real forms path on ConstFix's OWN website only (INV4, 15 Dec investigation).

    python -m leadbot.forms.selftest                                   # dry run: find, fill, screenshot, no click
    python -m leadbot.forms.selftest --send --confirm OWN-SITE-TEST    # one clearly labelled TEST submission

Same server, IP, browser, form reader, answers, fill and submit/proof code as a real send, but:
  - only https://constfix.co.uk (hard-coded; the chosen form and the page must still be on constfix.co.uk at click time),
  - the message is a fixed TEST text, no firm or messages row is created, nothing counts towards caps or stats,
  - at most one real submission per 20 hours (kv selftest_last), logged as event 'form_selftest'.
Then check sales@ for the site's own notification ("New quote request ...") and any auto-reply: that proves the whole
path (bot → site accepted → site's mail → Google → sales@) from this server. Ray allowed tests on our own site only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import browser as B
from . import submit as S
from .inspect import inspect_page

START = "https://constfix.co.uk/"
OWN_HOSTS = {"constfix.co.uk", "www.constfix.co.uk"}
CONFIRM = "OWN-SITE-TEST"
KV_LAST = "selftest_last"
MIN_GAP_S = 20 * 3600


def own_site(url: str | None) -> bool:
    return (urlparse(url or "").hostname or "").lower() in OWN_HOSTS


def test_text(ref: str) -> str:
    return (f"TEST - ConstFix lead bot self-test on our own website. Please ignore this message. Ref {ref}.\n\n"
            "Kind regards,\nRay, ConstFix Ltd")


def run(ctx, *, send: bool = False, confirm: str = "", browser=None, start: str = START,
        allow_hosts: set[str] | None = None) -> dict:
    hosts = allow_hosts or OWN_HOSTS
    ok_host = lambda u: (urlparse(u or "").hostname or "").lower() in hosts
    if not ok_host(start):
        return {"ok": False, "why": "self-test only runs on ConstFix's own website"}
    if send and confirm != CONFIRM:
        return {"ok": False, "why": f"--send needs --confirm {CONFIRM}"}
    if send:
        last = float(ctx.db.kv_get(KV_LAST) or 0)
        if time.time() - last < MIN_GAP_S:
            return {"ok": False, "why": "a self-test was already sent in the last 20 hours"}
    ref = "ST-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    firm = {"id": 0, "name": "ConstFix (own site self-test)", "domain": urlparse(start).hostname,
            "website": start, "form_url": None}
    out: dict = {"ok": False, "ref": ref, "send": send}
    with (B.managed_session() if browser is None else nullcontext(None)) as sess:
        br = sess.get() if sess is not None else browser
        page = B.new_page(br)
        try:
            notes, form, plan = inspect_page(ctx, firm, page, time.monotonic() + 90)
            out.update(form_url=notes.get("form_url"), captcha=bool(notes.get("captcha")),
                       fields=[{"role": st.get("role"), "act": st.get("act")} for st in plan][:20])
            if not form or not notes.get("has_form"):
                out["why"] = f"no form found ({notes.get('reason', '')})"
                return out
            if not ok_host(notes.get("form_url")) or not ok_host(page.url):
                out["why"] = "the chosen form is not on our own website: stopped"
                return out
            if notes.get("captcha"):
                out["why"] = "our own form has a CAPTCHA: the bot path can't be tested on it"
                return out
            ident = ctx.limits.get("identity", default={}) or {}
            values = {"name": ident.get("form_name", "Ray"), "first_name": ident.get("form_name", "Ray"),
                      "last_name": ident.get("form_last_name", ""), "company": ident.get("form_company", "ConstFix Ltd"),
                      "email": ident.get("form_email", ""), "phone": ident.get("form_phone", ""),
                      "phone_digits": re.sub(r"\D", "", ident.get("form_phone", "")), "subject": f"TEST {ref}",
                      "message": test_text(ref), "website": "https://constfix.co.uk", "job_title": "Manager"}
            fitted, why = S._fit_fields(values, plan)
            if fitted is None:
                out["why"] = f"could not fit our values: {why}"
                return out
            B.dismiss_consent(page)
            S._fill(page, plan, fitted, tick=True)
            out["filled_shot"] = S._shot(ctx, page, firm, "selftest-filled", form=form)
            if not send:
                out.update(ok=True, why="dry run: filled, nothing sent")
                return out
            if not ok_host(page.url):
                out["why"] = "page left our own website before the click: stopped"
                return out
            fields = [st["i"] for st in plan if st["act"] == "fill" and st["frame"] == form["frame"]]
            state = {"clicked": False, "allow_tick": True, "phone": ident.get("form_phone", ""),
                     "nudge_fields": [st["i"] for st in plan if st["act"] in ("fill", "select")
                                      and st["frame"] == form["frame"]],
                     "phone_fields": [st["i"] for st in plan if st["act"] == "fill" and st.get("role") == "phone"
                                      and st["frame"] == form["frame"]]}
            ctx.db.kv_set(KV_LAST, str(time.time()))
            status, detail, submitted = S._submit(page, form, wait_s=20.0, state=state, fields=fields, extra_s=10.0)
            proof = (state.get("before") or {}).get("proof") or {}
            out.update(ok=status == "sent", status=status, detail=detail[:200], submitted=submitted,
                       proof_level=proof.get("level"), proof_net=(proof.get("net") or "")[:200],
                       proof_text=(proof.get("text") or "")[:140])
            try:
                out["after_shot"] = S._shot(ctx, page, firm, "selftest-after", form=form)
            except Exception:
                pass
            ctx.db.log_event("form_selftest", source="forms", data={k: v for k, v in out.items() if k != "fields"})
            return out
        finally:
            B.close_page(page)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.selftest",
                                 description="Controlled test of the forms path on ConstFix's own website only.")
    ap.add_argument("--send", action="store_true", help="really submit one clearly labelled TEST (default: dry run)")
    ap.add_argument("--confirm", default="", help=f"must be {CONFIRM} with --send")
    a = ap.parse_args(argv)
    from ..context import build_context
    res = run(build_context(), send=a.send, confirm=a.confirm)
    print(json.dumps(res, indent=1, default=str))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

"""CAPTCHA assist (agent 14, Ray 15 Dec: "just show me the captcha, I fill it, then you submit").

The bot fills a CAPTCHA form honestly, exactly like the forms lane, shows Ray only the CAPTCHA area on his phone,
forwards his taps and typing, and clicks the form's own submit button once when he says "Done - submit".
The bot never solves, guesses, bypasses or outsources a CAPTCHA, and never calls a solving service.
See docs/CAPTCHA_ASSIST.md.
"""
from .core import (candidates, daily_max, done_today, form_ok_but_captcha, is_on, report_line, set_max, set_on)

__all__ = ["candidates", "daily_max", "done_today", "form_ok_but_captcha", "is_on", "report_line", "set_max",
           "set_on"]

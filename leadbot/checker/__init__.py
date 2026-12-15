"""Agent 3: verification, dedupe and compliance (see leadbot/interfaces.py)."""
from .check import check_firm, contact_sendable
from .gate import GmailError, gmail_hits, gmail_seen_domain, next_touch, send_gate

__all__ = ["check_firm", "send_gate", "gmail_seen_domain", "gmail_hits", "GmailError", "contact_sendable",
           "next_touch"]

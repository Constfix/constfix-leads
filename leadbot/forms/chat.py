"""Live-chat widgets (R3 round 1, 16 Dec): one table for the forms lane's safety guard and the read-only probe.

Safety guard (card 3): the forms lane reads every frame of a page (browser.analyse), and a message box with no <form>
around it can be taken as a contact widget. A chat widget that draws its box open on load must never be filled -
typing there would start a live chat or a bot conversation. So frames served by a chat provider, and boxes inside a
chat widget's own container, are never candidates (is_chat_frame / CHAT_FORMS_JS). Nothing else changes.

Probe (card 1): tools/chatprobe.py counts which widgets the firms without a usable form have, from the page cache.
No chat lane exists; one would be built (OFF) only if the probe finds ~60+ suitable firms.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

# (key, label, signature in the page HTML / script src, has an offline 'leave a message' form)
PROVIDERS: list[tuple[str, str, str, bool]] = [
    ("tawk", "Tawk.to", r"embed\.tawk\.to|va\.tawk\.to|Tawk_API", True),
    ("livechat", "LiveChat", r"cdn\.livechatinc\.com|secure\.livechatinc\.com|__lc\.license|wp-live-chat-software", True),
    ("zendesk_classic", "Zendesk Chat (Zopim)", r"v2\.zopim\.com|zopim\.com|\$zopim", True),
    ("zendesk_messaging", "Zendesk Messaging", r"static\.zdassets\.com/ekr/snippet\.js|zESettings", False),
    ("olark", "Olark", r"static\.olark\.com|olark\(", True),
    ("jivo", "JivoChat", r"code\.jivosite\.com|code\.jivo\.ru|jivo_api", True),
    ("smartsupp", "Smartsupp", r"smartsuppchat\.com|_smartsupp", True),
    ("tidio", "Tidio", r"code\.tidio\.co|tidioChatApi", False),
    ("crisp", "Crisp", r"client\.crisp\.chat|CRISP_WEBSITE_ID", False),
    ("intercom", "Intercom", r"widget\.intercom\.io|js\.intercomcdn\.com|intercomSettings", False),
    ("drift", "Drift", r"js\.driftt\.com|drift\.com/|driftt", False),
    ("hubspot_chat", "HubSpot chat", r"js\.usemessages\.com|hubspot\.com/conversations", False),
    ("freshchat", "Freshchat", r"wchat\.freshchat\.com|fcWidget", False),
    ("fb_customerchat", "Facebook Messenger plugin", r"xfbml\.customerchat|fb-customerchat", False),
    ("chatra", "Chatra", r"call\.chatra\.io|ChatraID", False),
    ("userlike", "Userlike", r"userlike-cdn-widgets|userlike\.com", False),
    ("zoho_salesiq", "Zoho SalesIQ", r"salesiq\.zoho", False),
    ("chatway", "Chatway", r"chatway\.app|chatway-live-chat", False),
    ("live_chat_3cx", "3CX / WP Live Chat", r"3cx-live-chat|wp-live-chat-support|call-us-live", False),
    ("leadconnector", "GoHighLevel / LeadConnector chat", r"leadconnectorhq\.com|msgsndr\.com|chat-widget", False),
    ("yomdel", "Yomdel", r"yomdel", False),
    ("moneypenny", "Moneypenny chat", r"moneypenny", False),
    ("click4assistance", "Click4Assistance", r"click4assistance", False),
    ("whoson", "WhosOn", r"whoson", False),
    ("landbot", "Landbot", r"landbot\.io", False),
    ("chatbot_com", "ChatBot.com", r"chatbot\.com/|cdn\.livechatinc\.com/widget-chatbot", False),
    ("whatsapp", "WhatsApp button", r"wa\.me/|api\.whatsapp\.com/send|joinchat|click-to-chat|chaty", False),
    ("fixflo", "Fixflo (flag only)", r"fixflo", False),
]
PROVIDER_RX = [(k, label, re.compile(rx, re.I), offline) for k, label, rx, offline in PROVIDERS]
OFFLINE_CAPABLE = {k for k, _l, _r, off in PROVIDERS if off}

# frames a chat provider serves (host + path of the frame's own address)
CHAT_FRAME = re.compile(
    r"tawk\.to|livechatinc\.com|zopim\.com|zdassets\.com|zendesk\.com/embeddable|olark\.com|jivosite\.com|jivo\.ru|"
    r"smartsuppchat\.com|tidio\.co|crisp\.chat|intercom\.io|intercomcdn\.com|driftt\.com|drift\.com|"
    r"usemessages\.com|hubspot\.com/conversations|freshchat\.com|freshworks\.com/.*chat|chatra\.io|userlike\.com|"
    r"salesiq\.zoho|chatway\.app|3cx\.|leadconnectorhq\.com|msgsndr\.com|yomdel|moneypenny|click4assistance|whoson|"
    r"landbot\.io|chatbot\.com|facebook\.com/plugins/customer_chat", re.I)
# a chat widget's own container in the page (id / class words)
CHAT_CONTAINER_SRC = (r"tawk|tidio|intercom|drift-|driftt|crisp|zopim|zendesk|livechat|lc_chat|olark|jivo|smartsupp|"
                      r"freshchat|fc_frame|chatway|leadconnector|lc-chat|hubspot-messages|hs-messages|chatra|userlike|"
                      r"salesiq|zsiq|wplc|wp-live-chat|3cx|landbot|chat-widget|chatwidget|live-chat|livechat-")
CHAT_CONTAINER = re.compile(CHAT_CONTAINER_SRC, re.I)

CHAT_FORMS_JS = r"""
(rxSrc) => {
  const rx = new RegExp(rxSrc, 'i');
  const out = [];
  document.querySelectorAll('[data-lbf]').forEach(f => {
    for (let a = f, k = 0; a && a !== document.body && k < 12; a = a.parentElement, k++) {
      const c = (typeof a.className === 'string' ? a.className : (a.getAttribute && a.getAttribute('class')) || '') + ' ' + (a.id || '');
      if (rx.test(c)) { out.push(f.getAttribute('data-lbf')); break; }
    }
  });
  return out;
}
"""


def is_chat_frame(url: str | None) -> bool:
    """The frame is a chat provider's own page (never a form we send)."""
    if not url or url.startswith(("about:", "data:", "javascript:")):
        return False
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return bool(CHAT_FRAME.search(f"{u.hostname or ''}{u.path or ''}"))


def providers_in(html: str) -> list[str]:
    """Chat providers whose signature is in the page's HTML / scripts (first match per provider)."""
    return [k for k, _l, rx, _o in PROVIDER_RX if rx.search(html or "")]

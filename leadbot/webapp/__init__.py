"""Ray's dashboard: a read-only Telegram Mini App opened from @ConstFixLeadsBot's menu button.

- auth.py    checks Telegram's signed initData on every API call (owner only)
- data.py    read-only queries on the bot's SQLite database
- page.py    the single phone-first page (inline CSS/JS, Telegram theme colours)
- server.py  tiny HTTP server (inside Docker, reached only through Caddy / the tunnel) + the menu button
"""

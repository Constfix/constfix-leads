"""PQQ / supplier application documents: prepare a filled copy for Ray (he checks, signs and sends it himself).

Word (.docx): every table row whose label cell matches a profile question gets the answer in its empty answer cell;
rows asking for bank / tax / ID / password details, signatures or declarations stay blank and are listed for Ray.
PDF or old .doc: the bot can't write into those, so it prepares an answers sheet (.docx) with every profile answer
under the usual PQQ headings, plus the list of things Ray must add himself.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from .fields import DECLARATION, MAP, SENSITIVE, values_for
from .profile import sensitive_problem

MAX_DOC_BYTES = 8_000_000
SIGN = re.compile(r"signature|signed|sign\s+here|print\s+name|date\s+signed", re.I)
SHEET_ORDER = [
    ("Company", ["company_name", "company_number", "vat_number", "company_type", "address_line1", "town", "postcode",
                 "country", "website", "year_established", "staff_count", "turnover", "director"]),
    ("Contact", ["contact_name", "contact_role", "email", "phone", "accounts_email", "hs_contact"]),
    ("Work and areas", ["trades", "areas", "response_time", "about"]),
    ("Accreditations and insurance", ["accreditations", "chas", "safecontractor", "waste_licence", "insurer",
                                      "insurance_policy", "public_liability", "employers_liability",
                                      "professional_indemnity", "insurance_expiry"]),
    ("References", ["references"]),
]
LABELS = {"company_name": "Company name", "company_number": "Company number", "vat_number": "VAT number",
          "company_type": "Company type", "address_line1": "Registered office", "town": "Town", "postcode": "Postcode",
          "country": "Country", "website": "Website", "year_established": "Trading since",
          "staff_count": "Number of people", "turnover": "Turnover band", "director": "Director",
          "contact_name": "Contact", "contact_role": "Role", "email": "Email", "phone": "Phone",
          "accounts_email": "Accounts email", "hs_contact": "Health & safety contact", "trades": "Trades",
          "areas": "Areas covered", "response_time": "Response times", "about": "About us",
          "accreditations": "Accreditations", "chas": "CHAS", "safecontractor": "SafeContractor",
          "waste_licence": "Waste carrier licence", "insurer": "Insurer", "insurance_policy": "Policy number",
          "public_liability": "Public liability", "employers_liability": "Employers' liability",
          "professional_indemnity": "Professional indemnity", "insurance_expiry": "Insurance valid to",
          "references": "References"}
RAY_ADDS = ["Bank details for payments (you type them)", "UTR / tax references, if asked (you type them)",
            "Signature and date, and any declaration (you read and sign)",
            "Health & safety policy / method statements, if asked (attach yours)"]


def _answer(key: str, vals: dict) -> str:
    v = vals.get(key, "")
    if key in ("public_liability", "employers_liability", "professional_indemnity") and v:
        return f"£{int(re.sub(r'[^0-9]', '', v) or 0):,}"
    if key == "insurance_expiry" and v:
        y, m, d = v.split("-")
        return f"{d}/{m}/{y}"
    return v


def _what(text: str) -> str | None:
    for k, pat in MAP:
        if re.search(pat, text, re.I):
            return k
    return None


def fill_docx(data: bytes, prof: dict) -> tuple[bytes, list[str], list[str]]:
    """-> (filled .docx bytes, labels filled, labels left for Ray). Raises on a file python-docx can't open."""
    import docx                                     # python-docx
    d = docx.Document(io.BytesIO(data))
    vals = values_for(prof)
    filled, left = [], []
    for table in d.tables:
        for row in table.rows:
            cells = row.cells
            if len(cells) < 2:
                continue
            label = cells[0].text.strip()
            if not label or cells[1].text.strip():
                continue
            if SENSITIVE.search(label) or SIGN.search(label) or DECLARATION.search(label):
                left.append(label[:80])
                continue
            key = _what(label.lower())
            ans = _answer(key, vals) if key else ""
            if ans and not sensitive_problem(ans, "company_number" if key == "company_number" else
                                             "vat_number" if key == "vat_number" else
                                             "contact_phone" if key == "phone" else ""):
                cells[1].text = ans
                filled.append(label[:80])
            else:
                left.append(label[:80])
    out = io.BytesIO()
    d.save(out)
    return out.getvalue(), filled, left


def answers_sheet(prof: dict, title: str) -> bytes:
    """A .docx with every answer under the usual PQQ headings and what Ray must add himself."""
    import docx
    vals = values_for(prof)
    d = docx.Document()
    d.add_heading(f"ConstFix Ltd: answers for {title}"[:120], level=1)
    for head, keys in SHEET_ORDER:
        d.add_heading(head, level=2)
        t = d.add_table(rows=0, cols=2)
        for k in keys:
            ans = _answer(k, vals)
            if not ans:
                continue
            r = t.add_row().cells
            r[0].text, r[1].text = LABELS.get(k, k), ans
    d.add_heading("You add these yourself", level=2)
    for x in RAY_ADDS:
        d.add_paragraph(x, style="List Bullet")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def download(ctx, url: str) -> bytes | None:
    """Polite download (robots.txt respected), size-capped. None when not allowed / not reachable."""
    f = ctx.fetcher
    try:
        if not f.allowed(url):
            return None
        with f.client.stream("GET", url) as r:
            if r.status_code != 200:
                return None
            chunks, size = [], 0
            for ch in r.iter_bytes():
                size += len(ch)
                if size > MAX_DOC_BYTES:
                    return None
                chunks.append(ch)
            return b"".join(chunks)
    except Exception:
        return None


def prepare(ctx, firm, url: str, prof: dict) -> tuple[Path, list[str], list[str]]:
    """-> (path of the prepared .docx, filled labels, left labels)."""
    outdir = Path(ctx.settings.data_dir) / "registrations"
    outdir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-z0-9.-]+", "-", (firm["domain"] or str(firm["id"])).lower()).strip("-")[:60]
    data = download(ctx, url) if url.lower().split("?")[0].endswith(".docx") else None
    if data:
        try:
            out, filled, left = fill_docx(data, prof)
            p = outdir / f"{firm['id']}-{safe}-pqq-filled.docx"
            p.write_bytes(out)
            return p, filled, left
        except Exception:
            pass
    p = outdir / f"{firm['id']}-{safe}-answers.docx"
    p.write_bytes(answers_sheet(prof, firm["name"] or safe))
    return p, ["answers sheet (all profile answers)"], RAY_ADDS

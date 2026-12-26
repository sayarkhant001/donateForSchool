"""
api/verify.py — Public QR Certificate Verification portal.
Access: GET /api/verify?sid=...&amt=...&dt=...&tx=...&name=...&sig=...
"""
import html
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from lib import cert, sheets


def render_verify_html(params: dict[str, list[str]]) -> tuple[int, str]:
    """Validate certificate query params & optional Sheets cross-check and render clean HTML badge."""
    sid = (params.get("sid", [""])[0] or "").strip()
    amt = (params.get("amt", [""])[0] or "").strip()
    dt = (params.get("dt", [""])[0] or "").strip()
    tx = (params.get("tx", [""])[0] or "").strip()
    name = (params.get("name", [""])[0] or "").strip()
    sig = (params.get("sig", [""])[0] or "").strip()

    sig_valid = cert.verify_cert_signature(sid, amt, dt, tx, sig) if (sid and amt and dt and sig) else False

    sheet_status = "Cryptographic HMAC Verified"
    if sig_valid and tx:
        try:
            ws = sheets.get_sheet(sheets._DONATIONS_SHEET)
            hdr_row, headers, rows = sheets._read_table(ws, "Submitted At", sheets._DONATIONS_HEADERS)
            tx_idx = headers.index("Transaction ID") if "Transaction ID" in headers else 9
            st_idx = headers.index("Status") if "Status" in headers else 14
            for r in rows[hdr_row:]:
                r_tx = r[tx_idx].strip() if len(r) > tx_idx else ""
                if r_tx and r_tx == tx:
                    st_val = (r[st_idx].strip() if len(r) > st_idx else "Confirmed") or "Confirmed"
                    if st_val.lower() == "rejected":
                        sig_valid = False
                        sheet_status = "Revoked / Rejected in School Ledger"
                    else:
                        sheet_status = f"Verified in School Ledger ({st_val})"
                    break
        except Exception:
            pass
    if sig_valid:
        try:
            ws_c = sheets.get_sheet(sheets._CERTIFICATES_SHEET)
            c_recs = sheets._table_records(ws_c, "Certificate ID", sheets._CERTIFICATES_HEADERS)
            for cr in reversed(c_recs):
                if (
                    str(cr.get("Verify Signature", "")).strip().lower() == sig.lower()
                    or (tx and str(cr.get("Transaction ID", "")).strip() == tx)
                ):
                    cid = str(cr.get("Certificate ID", "")).strip()
                    if cid:
                        sheet_status = f"Verified Official Ledger ({cid})"
                    break
        except Exception:
            pass

    badge_bg = "#ecfdf5" if sig_valid else "#fef2f2"
    badge_fg = "#065f46" if sig_valid else "#991b1b"
    badge_border = "#10b981" if sig_valid else "#ef4444"
    icon = "✅" if sig_valid else "❌"
    title_txt = "AUTHENTIC SCHOOL CERTIFICATE" if sig_valid else "INVALID OR TAMPERED CERTIFICATE"
    sub_txt = (
        "This donation certificate carries a valid digital signature issued by Yesagyo Federal High School (Online)."
        if sig_valid
        else "The verification signature does not match our official records. Please contact School Finance Admin."
    )

    body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>YFHS Certificate Verification</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f3f7f5; color: #0f172a; margin: 0; padding: 24px 16px; display: flex; justify-content: center; }}
    .card {{ max-width: 480px; width: 100%; background: #ffffff; border-radius: 18px; box-shadow: 0 12px 32px rgba(15, 61, 46, 0.12); overflow: hidden; border: 1px solid #d1fae5; }}
    .hero {{ background: #0f3d2e; color: #ffffff; padding: 20px 24px; text-align: center; }}
    .hero h1 {{ margin: 0; font-size: 18px; letter-spacing: .3px; }}
    .hero p {{ margin: 4px 0 0; font-size: 13px; color: #a7f3d0; }}
    .status {{ margin: 20px; padding: 14px 16px; border-radius: 12px; background: {badge_bg}; color: {badge_fg}; border: 1.5px solid {badge_border}; font-weight: 700; text-align: center; font-size: 15px; }}
    .note {{ margin: 0 20px 16px; font-size: 13px; color: #475569; line-height: 1.5; text-align: center; }}
    .rows {{ margin: 0 20px 22px; border: 1px solid #e2e8f0; border-radius: 12px; overflow: hidden; }}
    .row {{ display: flex; justify-content: space-between; padding: 11px 14px; border-bottom: 1px solid #f1f5f9; font-size: 14px; gap: 12px; }}
    .row:last-child {{ border-bottom: none; }}
    .lbl {{ color: #64748b; font-weight: 500; }}
    .val {{ color: #0f172a; font-weight: 600; text-align: right; word-break: break-word; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="hero">
      <h1>🎓 Yesagyo Federal High School (Online)</h1>
      <p>Official Donation Certificate Credential Portal</p>
    </div>
    <div class="status">{icon} {title_txt}</div>
    <p class="note">{html.escape(sub_txt)}</p>
    <div class="rows">
      <div class="row"><span class="lbl">Recipient</span><span class="val">{html.escape(name or sid or '-')}</span></div>
      <div class="row"><span class="lbl">Student ID</span><span class="val">{html.escape(sid or '-')}</span></div>
      <div class="row"><span class="lbl">Confirmed Amount</span><span class="val">{html.escape(amt or '0')} Ks</span></div>
      <div class="row"><span class="lbl">Issue Date</span><span class="val">{html.escape(dt or '-')}</span></div>
      <div class="row"><span class="lbl">Transaction Ref</span><span class="val">{html.escape(tx or '-')}</span></div>
      <div class="row"><span class="lbl">Ledger Status</span><span class="val">{html.escape(sheet_status)}</span></div>
      <div class="row"><span class="lbl">Signature</span><span class="val"><code>{html.escape(sig[:16] or '-')}</code></span></div>
    </div>
  </div>
</body>
</html>"""
    return (200 if sig_valid else 400), body


class handler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        raw = self.headers.get("X-Forwarded-Uri", "") or self.path
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        status, html_body = render_verify_html(qs)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html_body.encode("utf-8"))

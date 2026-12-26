"""
api/webapp.py — Telegram Mini App (In-Bot WebApp) Dashboard for DonatingBot.

Features:
  1. Cryptographic authentication via Telegram WebApp `initData` HMAC-SHA256 (`BOT_TOKEN`).
  2. Student / Parent View:
     - Personal donation history (Confirmed, Pending, Rejected)
     - Direct QR Verification & certificate summary links
     - Class & School Fundraising Progress Bars + Payment Method breakdown
  3. Admin Dashboard (visible strictly to verified Admins):
     - Side-by-side Pending Receipts queue with Zoomable Screenshot viewer,
       Entered vs OCR comparison, editable Amount input, and 1-Tap Approve / Reject
     - Safety Reports tab (Homework 0-cost flagged media with click-to-unblur preview,
       1-Tap Approve Delete from Group, or Dismiss)

Routes (Vercel Python Serverless Function):
  GET  /api/webapp                       -> Responsive Mini App HTML UI
  GET  /api/webapp?action=bootstrap      -> Authenticated JSON data for UI
  GET  /api/webapp?action=proxy_image    -> Authenticated image proxy (Drive / Telegram)
  POST /api/webapp                       -> Authenticated Admin actions (confirm/reject/report)
"""
import hashlib
import hmac
import html
import json
import os
import re
import time
import types
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, parse_qsl, urlparse

from lib import cert, config, drive, moderation, security, sheets, state


# ─── Telegram Mini App initData Cryptographic Verification ─────────────────────

def verify_telegram_init_data(
    init_data: str,
    bot_token: str | None = None,
    max_age_seconds: int = 86400,
) -> dict | None:
    """
    Validate Telegram WebApp `initData` according to official Bot API specification:
      secret_key = HMAC-SHA256("WebAppData", bot_token)
      hash       = HMAC-SHA256(secret_key, sorted key=value lines excluding hash)
    Returns parsed auth dict with `user_id` & `user` on success, or None if invalid/expired.
    """
    token = (bot_token if bot_token is not None else config.BOT_TOKEN) or ""
    raw = (init_data or "").strip()
    if not raw or not token:
        return None

    try:
        pairs = parse_qsl(raw, keep_blank_values=True)
    except Exception:
        return None

    kv = dict(pairs)
    provided_hash = kv.get("hash", "").strip().lower()
    if not provided_hash:
        return None

    auth_date_raw = kv.get("auth_date", "").strip()
    if auth_date_raw.isdigit() and max_age_seconds > 0:
        age = time.time() - int(auth_date_raw)
        if age < -300 or age > max_age_seconds:
            return None

    check_lines = sorted(f"{k}={v}" for k, v in pairs if k != "hash")
    data_check_string = "\n".join(check_lines).encode("utf-8")

    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string, hashlib.sha256).hexdigest().lower()

    if not hmac.compare_digest(computed_hash, provided_hash):
        return None

    user_obj: dict = {}
    if "user" in kv and kv["user"]:
        try:
            parsed_user = json.loads(kv["user"])
            if isinstance(parsed_user, dict):
                user_obj = parsed_user
        except Exception:
            return None

    uid = user_obj.get("id")
    try:
        user_id = int(uid)
    except Exception:
        return None

    return {
        "user_id": user_id,
        "user": user_obj,
        "auth_date": int(auth_date_raw) if auth_date_raw.isdigit() else 0,
    }


def _extract_drive_file_id(ref: str) -> str:
    """Extract a Google Drive file ID from a URL or validate a raw ID."""
    txt = (ref or "").strip()
    if not txt:
        return ""
    m = re.search(r"/file/d/([A-Za-z0-9_-]{10,80})", txt) or re.search(
        r"[?&]id=([A-Za-z0-9_-]{10,80})", txt
    )
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,80}", txt):
        return txt
    return ""


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(float(str(val or "0").replace(",", "").strip()))
    except Exception:
        return default


def _build_admin_user_proxy(auth: dict) -> types.SimpleNamespace:
    user = auth.get("user") or {}
    return types.SimpleNamespace(
        id=auth["user_id"],
        first_name=user.get("first_name", ""),
        last_name=user.get("last_name", ""),
        username=user.get("username", ""),
    )


def _compute_fundraising_progress() -> dict:
    """Compute school-wide & per-class progress for Mini App progress bars."""
    all_stats = sheets._aggregate_stats("", "all")
    month_stats = sheets.get_monthly_stats()

    school_goal = max(
        _safe_int(sheets.get_setting("fundraising_goal_ks", "5000000"), 5000000),
        100000,
    )
    class_goal = max(
        _safe_int(sheets.get_setting("fundraising_class_goal_ks", "1000000"), 1000000),
        50000,
    )

    school_total = _safe_int(all_stats.get("total_entered_ks", 0))
    month_total = _safe_int(month_stats.get("total_entered_ks", 0))
    classes_cfg = sheets.get_all_classes(active_only=True)
    by_class_raw = dict(all_stats.get("by_class") or {})
    for cls in classes_cfg:
        by_class_raw.setdefault(cls, 0)

    class_bars = []
    for cls, amt in sorted(by_class_raw.items(), key=lambda item: (-item[1], item[0])):
        amt_int = _safe_int(amt)
        pct = min(100, round((amt_int / class_goal) * 100, 1)) if class_goal else 0
        class_bars.append({
            "class_name": cls,
            "amount_ks": amt_int,
            "goal_ks": class_goal,
            "percent": pct,
        })

    return {
        "month_label": sheets.month_tab_name(),
        "month_total_ks": month_total,
        "month_confirmed_count": _safe_int(month_stats.get("total_count", 0)),
        "school_total_ks": school_total,
        "school_confirmed_count": _safe_int(all_stats.get("total_count", 0)),
        "school_goal_ks": school_goal,
        "school_percent": min(100, round((school_total / school_goal) * 100, 1)) if school_goal else 0,
        "by_method": all_stats.get("by_method") or {"KBZ": 0, "Wave": 0, "NUG": 0},
        "class_bars": class_bars,
    }


def build_bootstrap_payload(auth: dict, base_url: str = "") -> dict:
    """Assemble authenticated Mini App payload for students and (if authorized) admins."""
    user_id = int(auth["user_id"])
    user_info = auth.get("user") or {}
    is_admin = security.is_admin(user_id)
    role = security.get_admin_role(user_id) or "Member"
    can_finance = security.can_manage_finance(user_id)
    can_groups = security.can_manage_groups(user_id)

    my_raw = sheets.get_donations_by_user(user_id)
    my_donations = []
    my_confirmed_total = 0
    for rec in my_raw:
        status = str(rec.get("Status", "Pending") or "Pending").strip()
        ent_amt = _safe_int(rec.get("Entered Amount (Ks)", 0))
        conf_amt = _safe_int(rec.get("Confirmed Amount (Ks)", 0) or ent_amt)
        sid = str(rec.get("Student ID", "") or "")
        tx_id = str(rec.get("Transaction ID", "") or "")
        sub_at = str(rec.get("Submitted At", "") or "")
        conf_at = str(rec.get("Confirmed At", "") or sub_at)

        verify_url = ""
        if status.lower() == "confirmed":
            my_confirmed_total += conf_amt
            verify_url = cert.build_verify_url(
                student_id=sid,
                amount=str(conf_amt),
                date_text=conf_at[:10],
                tx_id=tx_id,
                recipient=str(rec.get("Submitted By", "") or user_info.get("first_name", "") or sid),
            )

        my_donations.append({
            "row_num": rec.get("row_num", 0),
            "student_id": sid,
            "class_name": str(rec.get("Class", "") or ""),
            "method": str(rec.get("Payment Method", "") or ""),
            "entered_amount_ks": ent_amt,
            "confirmed_amount_ks": conf_amt if status.lower() == "confirmed" else 0,
            "transaction_id": tx_id,
            "status": status,
            "submitted_at": sub_at,
            "confirmed_at": str(rec.get("Confirmed At", "") or ""),
            "verify_url": verify_url,
        })

    my_certificates = []
    for cr in sheets.get_certificates_by_user(user_id):
        my_certificates.append({
            "certificate_id": str(cr.get("Certificate ID", "") or ""),
            "issued_at": str(cr.get("Issued At", "") or ""),
            "student_id": str(cr.get("Student ID", "") or ""),
            "class_name": str(cr.get("Class", "") or ""),
            "recipient_name": str(cr.get("Recipient Name", "") or ""),
            "amount_ks": _safe_int(cr.get("Confirmed Amount (Ks)", 0)),
            "transaction_id": str(cr.get("Transaction ID", "") or ""),
            "issuance_type": str(cr.get("Issuance Type", "") or ""),
            "verify_url": str(cr.get("Verify URL", "") or ""),
        })

    pending_donations = []
    safety_reports = []
    if can_finance:
        for p in sheets.get_pending_donations():
            ss_link = str(p.get("Screenshot Link", "") or "").strip()
            drive_id = _extract_drive_file_id(ss_link)
            pending_donations.append({
                "row_num": int(p.get("row_num", 0)),
                "student_id": str(p.get("Student ID", "") or ""),
                "class_name": str(p.get("Class", "") or ""),
                "method": str(p.get("Payment Method", "") or ""),
                "entered_amount_ks": _safe_int(p.get("Entered Amount (Ks)", 0)),
                "ss_amount_ks": _safe_int(p.get("SS Amount (Ks)", 0)),
                "amount_match": str(p.get("Amount Match", "") or ""),
                "from_account": str(p.get("From Account", "") or ""),
                "to_account": str(p.get("To Account", "") or ""),
                "transaction_id": str(p.get("Transaction ID", "") or ""),
                "date_time": str(p.get("Transaction Date & Time", "") or ""),
                "submitted_at": str(p.get("Submitted At", "") or ""),
                "submitted_by": str(p.get("Submitted By", "") or ""),
                "telegram_user_id": str(p.get("Telegram User ID", "") or ""),
                "screenshot_link": ss_link,
                "drive_file_id": drive_id,
            })

    if can_groups:
        for r in sheets.get_safety_reports(limit=40):
            safety_reports.append({
                "report_id": str(r.get("Report ID", "") or ""),
                "timestamp": str(r.get("Timestamp", "") or ""),
                "chat_id": str(r.get("Chat ID", "") or ""),
                "chat_title": str(r.get("Chat Title", "") or ""),
                "category": str(r.get("Category", "") or ""),
                "sender_name": str(r.get("Username", "") or r.get("User ID", "") or ""),
                "media_type": str(r.get("Media Type", "") or ""),
                "media_file_id": str(r.get("File ID", "") or ""),
                "detector_tier": "Zero-Cost Guard" if str(r.get("Category", "")).lower() == "homework" else "Auto Guard",
                "reason": str(r.get("Reason", "") or ""),
                "phash": str(r.get("Image Hash", "") or ""),
                "status": str(r.get("Status", "Pending") or "Pending"),
                "reviewed_by": str(r.get("Reviewed By", "") or ""),
            })

    return {
        "ok": True,
        "viewer": {
            "user_id": user_id,
            "name": f"{user_info.get('first_name', '')} {user_info.get('last_name', '')}".strip()
            or user_info.get("username", "")
            or str(user_id),
            "username": user_info.get("username", ""),
            "role": role,
            "is_admin": is_admin,
            "can_finance": can_finance,
            "can_groups": can_groups,
        },
        "system": {
            "state_backend": state.backend_name(),
            "distributed_kv": state.is_distributed_enabled(),
        },
        "progress": _compute_fundraising_progress(),
        "my_summary": {
            "confirmed_total_ks": my_confirmed_total,
            "donations_count": len(my_donations),
            "certificates_count": len(my_certificates),
        },
        "my_donations": my_donations,
        "my_certificates": my_certificates,
        "pending_donations": pending_donations,
        "safety_reports": safety_reports,
    }


def handle_webapp_action(auth: dict, body: dict) -> tuple[int, dict]:
    """Execute authenticated Admin POST actions from the Mini App."""
    user_id = int(auth["user_id"])
    if not security.is_admin(user_id):
        return 403, {"ok": False, "error": "Admin access required"}

    action = str(body.get("action", "") or "").strip()
    admin_proxy = _build_admin_user_proxy(auth)
    admin_name = (
        f"{admin_proxy.first_name} {admin_proxy.last_name}".strip()
        or admin_proxy.username
        or str(user_id)
    )

    from api import index as bot_index

    if action == "confirm_donation":
        if not security.can_manage_finance(user_id):
            return 403, {"ok": False, "error": "Finance or Super Admin role required"}
        row_num = _safe_int(body.get("row_num", 0))
        custom_raw = body.get("custom_amount")
        custom_amt = None
        if custom_raw is not None and str(custom_raw).strip():
            cleaned = re.sub(r"[^0-9]", "", str(custom_raw))
            if not cleaned or int(cleaned) <= 0:
                return 400, {"ok": False, "error": "Invalid custom_amount"}
            custom_amt = cleaned
        ok, msg = bot_index._confirm_and_issue_certificate(admin_proxy, row_num, custom_amount=custom_amt)
        return (200 if ok else 400), {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg)}

    if action == "reject_donation":
        if not security.can_manage_finance(user_id):
            return 403, {"ok": False, "error": "Finance or Super Admin role required"}
        row_num = _safe_int(body.get("row_num", 0))
        ok, msg = bot_index._reject_pending_donation(admin_proxy, row_num)
        return (200 if ok else 400), {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg)}

    if action == "delete_report_media":
        if not security.can_manage_groups(user_id):
            return 403, {"ok": False, "error": "Group Admin or Super Admin role required"}
        rid = str(body.get("report_id", "") or "").strip()
        if not rid:
            return 400, {"ok": False, "error": "Missing report_id"}
        ok, msg = moderation.approve_report_removal(bot_index.bot, rid, admin_name, admin_id=user_id)
        return (200 if ok else 400), {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg)}

    if action == "dismiss_report":
        if not security.can_manage_groups(user_id):
            return 403, {"ok": False, "error": "Group Admin or Super Admin role required"}
        rid = str(body.get("report_id", "") or "").strip()
        if not rid:
            return 400, {"ok": False, "error": "Missing report_id"}
        ok, msg = moderation.dismiss_safety_report(rid, admin_name, admin_id=user_id)
        return (200 if ok else 400), {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg)}

    return 400, {"ok": False, "error": f"Unknown action: {action}"}


def _fetch_proxy_image(kind: str, ref: str) -> tuple[bytes | None, str]:
    """Download image bytes from Google Drive or Telegram Bot API for authenticated admins."""
    if kind == "drive":
        file_id = _extract_drive_file_id(ref)
        if not file_id:
            return None, ""
        try:
            svc = drive._get_service()
            meta = svc.files().get(
                fileId=file_id, fields="mimeType", supportsAllDrives=True
            ).execute()
            mime = meta.get("mimeType") or "image/jpeg"
            raw = svc.files().get_media(fileId=file_id, supportsAllDrives=True).execute()
            if isinstance(raw, bytes) and raw:
                return raw, mime
        except Exception as e:
            print(f"[webapp] drive proxy failed: {e}")
        return None, ""

    if kind == "tg":
        if not ref or len(ref) > 200:
            return None, ""
        try:
            from api import index as bot_index
            finfo = bot_index.bot.get_file(ref)
            raw = bot_index.bot.download_file(finfo.file_path)
            fpath = (finfo.file_path or "").lower()
            mime = "image/jpeg"
            if fpath.endswith(".png"):
                mime = "image/png"
            elif fpath.endswith(".webp"):
                mime = "image/webp"
            elif fpath.endswith(".gif"):
                mime = "image/gif"
            if isinstance(raw, bytes) and raw:
                return raw, mime
        except Exception as e:
            print(f"[webapp] telegram file proxy failed: {e}")
        return None, ""

    return None, ""


# ─── Responsive HTML5 Mini App UI ─────────────────────────────────────────────

def render_webapp_html(initial_mode: str = "") -> str:
    mode_js = json.dumps(initial_mode or "")
    return f"""<!DOCTYPE html>
<html lang="my">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
  <title>School Assistant — Donation & Safety Mini App</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    :root {{
      --bg: var(--tg-theme-bg-color, #0b1120);
      --card: var(--tg-theme-secondary-bg-color, #111827);
      --text: var(--tg-theme-text-color, #f8fafc);
      --muted: var(--tg-theme-hint-color, #94a3b8);
      --accent: var(--tg-theme-button-color, #2563eb);
      --accent-text: var(--tg-theme-button-text-color, #ffffff);
      --border: rgba(148, 163, 184, 0.18);
      --ok: #10b981;
      --warn: #f59e0b;
      --bad: #ef4444;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: "Pyidaungsu", "Noto Sans Myanmar", "Segoe UI", system-ui, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 14px 14px 48px;
      line-height: 1.5;
    }}
    .wrap {{ max-width: 780px; margin: 0 auto; }}
    .topbar {{
      display: flex; align-items: center; justify-content: space-between;
      gap: 10px; margin-bottom: 14px; padding: 14px 16px;
      background: linear-gradient(135deg, rgba(37,99,235,0.2), rgba(14,165,233,0.12));
      border: 1px solid var(--border); border-radius: 16px;
    }}
    .topbar h1 {{ font-size: 17px; font-weight: 700; }}
    .topbar p {{ font-size: 12px; color: var(--muted); }}
    .pill {{
      display: inline-block; padding: 4px 10px; border-radius: 999px;
      font-size: 11px; font-weight: 700; background: rgba(37,99,235,0.18);
      color: #60a5fa; border: 1px solid rgba(96,165,250,0.25); white-space: nowrap;
    }}
    .tabs {{
      display: flex; gap: 6px; overflow-x: auto; margin-bottom: 14px; padding-bottom: 2px;
    }}
    .tab-btn {{
      flex: 1 0 auto; padding: 9px 13px; border-radius: 12px; border: 1px solid var(--border);
      background: var(--card); color: var(--muted); font-weight: 700; font-size: 13px;
      cursor: pointer; transition: .15s;
    }}
    .tab-btn.active {{
      background: var(--accent); color: var(--accent-text); border-color: transparent;
    }}
    .card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: 16px; padding: 14px 16px; margin-bottom: 12px;
    }}
    .card-title {{ font-size: 14px; font-weight: 700; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }}
    .prog-track {{
      width: 100%; height: 11px; background: rgba(148,163,184,0.15);
      border-radius: 999px; overflow: hidden; margin: 7px 0;
    }}
    .prog-fill {{
      height: 100%; background: linear-gradient(90deg, #2563eb, #10b981);
      border-radius: 999px; transition: width .4s ease;
    }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 10px; }}
    .kpi {{
      background: rgba(15, 23, 42, 0.45); border: 1px solid var(--border);
      border-radius: 12px; padding: 9px 10px; text-align: center;
    }}
    .kpi small {{ display: block; font-size: 11px; color: var(--muted); }}
    .kpi b {{ font-size: 13px; }}
    .item-row {{
      border: 1px solid var(--border); border-radius: 14px; padding: 12px;
      margin-bottom: 10px; background: rgba(15, 23, 42, 0.32);
    }}
    .badge {{
      display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
    }}
    .b-Confirmed {{ background: rgba(16,185,129,.18); color: #34d399; }}
    .b-Pending {{ background: rgba(245,158,11,.18); color: #fbbf24; }}
    .b-Rejected, .b-Removed {{ background: rgba(239,68,68,.18); color: #f87171; }}
    .b-Dismissed {{ background: rgba(148,163,184,.18); color: #cbd5e1; }}
    .split-grid {{ display: grid; grid-template-columns: 1fr; gap: 12px; }}
    @media (min-width: 640px) {{ .split-grid {{ grid-template-columns: 230px 1fr; }} }}
    .ss-frame {{
      background: #020617; border: 1px solid var(--border); border-radius: 12px;
      min-height: 200px; max-height: 300px; overflow: hidden;
      display: flex; align-items: center; justify-content: center; position: relative; cursor: zoom-in;
    }}
    .ss-frame img {{ max-width: 100%; max-height: 295px; object-fit: contain; }}
    .blur-media {{ filter: blur(18px); transition: filter .2s; }}
    .meta-table {{ width: 100%; font-size: 12.5px; border-collapse: collapse; margin-bottom: 10px; }}
    .meta-table td {{ padding: 4px 0; vertical-align: top; }}
    .meta-table td:first-child {{ color: var(--muted); width: 42%; }}
    .ctrl-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }}
    input[type="number"], input[type="text"] {{
      width: 140px; padding: 8px 10px; border-radius: 10px; border: 1px solid var(--border);
      background: rgba(15,23,42,.65); color: var(--text); font-size: 13px;
    }}
    .btn {{
      padding: 8px 12px; border-radius: 10px; border: none; font-weight: 700;
      font-size: 12.5px; cursor: pointer; text-decoration: none; display: inline-flex;
      align-items: center; gap: 5px;
    }}
    .btn-ok {{ background: var(--ok); color: #052e16; }}
    .btn-bad {{ background: var(--bad); color: #fff; }}
    .btn-ghost {{ background: rgba(148,163,184,0.16); color: var(--text); }}
    .btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
    #toast {{
      position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
      background: #1e293b; color: #fff; border: 1px solid rgba(255,255,255,.15);
      padding: 10px 16px; border-radius: 12px; font-size: 13px; display: none; z-index: 60;
    }}
    #lightbox {{
      position: fixed; inset: 0; background: rgba(2,6,23,.92); display: none;
      align-items: center; justify-content: center; flex-direction: column; z-index: 80; padding: 14px;
    }}
    #lightbox-viewport {{
      width: 100%; height: 82vh; overflow: auto; display: flex;
      align-items: center; justify-content: center;
    }}
    #lightbox img {{ transition: transform .15s ease; transform-origin: center center; max-width: 95%; max-height: 80vh; }}
    .lb-bar {{ display: flex; gap: 10px; margin-top: 10px; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1>🏫 School Assistant Mini App</h1>
      <p id="user-sub">Authenticating with Telegram...</p>
    </div>
    <span id="kv-badge" class="pill">⏳ Loading</span>
  </div>

  <div class="tabs" id="tabs-bar">
    <button class="tab-btn active" data-tab="progress">📈 Monthly Progress</button>
    <button class="tab-btn" data-tab="history">💰 My Donations</button>
    <button class="tab-btn" data-tab="certs">🏅 Certificate Records</button>
    <button class="tab-btn" data-tab="admin-pending" id="tab-admin-pending" style="display:none">⏳ Approve Queue</button>
    <button class="tab-btn" data-tab="admin-reports" id="tab-admin-reports" style="display:none">🚨 Safety Reports</button>
  </div>

  <div id="view-progress"></div>
  <div id="view-history" style="display:none"></div>
  <div id="view-certs" style="display:none"></div>
  <div id="view-admin-pending" style="display:none"></div>
  <div id="view-admin-reports" style="display:none"></div>
</div>

<div id="lightbox">
  <div id="lightbox-viewport"><img id="lb-img" alt="Receipt Zoom" /></div>
  <div class="lb-bar">
    <button class="btn btn-ghost" onclick="zoomLb(-0.35)">➖ Zoom Out</button>
    <button class="btn btn-ghost" onclick="resetZoom()">🔄 Reset</button>
    <button class="btn btn-ghost" onclick="zoomLb(0.35)">➕ Zoom In</button>
    <button class="btn btn-bad" onclick="closeLb()">✖ Close</button>
  </div>
</div>

<div id="toast"></div>

<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {{ try {{ tg.ready(); tg.expand(); }} catch (e) {{}} }}
const INIT_DATA = tg && tg.initData ? tg.initData : new URLSearchParams(location.search).get("initData") || "";
const INITIAL_MODE = {mode_js};
let STATE = null;
let LB_SCALE = 1;
const BLOB_URLS = {{}};

function esc(s) {{
  return String(s ?? "").replace(/[&<>\"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function fmtKs(n) {{ return Number(n || 0).toLocaleString() + " Ks"; }}
function showToast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg; t.style.display = "block";
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => t.style.display = "none", 3200);
}}

function switchTab(name) {{
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  ["progress", "history", "certs", "admin-pending", "admin-reports"].forEach(v => {{
    document.getElementById("view-" + v).style.display = (v === name) ? "block" : "none";
  }});
}}
document.getElementById("tabs-bar").addEventListener("click", e => {{
  const btn = e.target.closest(".tab-btn");
  if (btn) switchTab(btn.dataset.tab);
}});

async function loadProxyImg(imgEl, kind, ref) {{
  if (!ref) return;
  const key = kind + ":" + ref;
  if (BLOB_URLS[key]) {{ imgEl.src = BLOB_URLS[key]; return; }}
  try {{
    const url = `/api/webapp?action=proxy_image&kind=${{encodeURIComponent(kind)}}&ref=${{encodeURIComponent(ref)}}`;
    const r = await fetch(url, {{ headers: {{ "X-Telegram-Init-Data": INIT_DATA }} }});
    if (!r.ok) return;
    const blob = await r.blob();
    const objUrl = URL.createObjectURL(blob);
    BLOB_URLS[key] = objUrl;
    imgEl.src = objUrl;
  }} catch (e) {{}}
}}

function openLb(src) {{
  if (!src) return;
  LB_SCALE = 1;
  const img = document.getElementById("lb-img");
  img.src = src;
  img.style.transform = "scale(1)";
  document.getElementById("lightbox").style.display = "flex";
}}
function zoomLb(delta) {{
  LB_SCALE = Math.max(0.6, Math.min(4.0, LB_SCALE + delta));
  document.getElementById("lb-img").style.transform = `scale(${{LB_SCALE}})`;
}}
function resetZoom() {{ LB_SCALE = 1; zoomLb(0); }}
function closeLb() {{ document.getElementById("lightbox").style.display = "none"; }}

async function postAction(payload, btnEl) {{
  if (btnEl) btnEl.disabled = true;
  try {{
    const res = await fetch("/api/webapp", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "X-Telegram-Init-Data": INIT_DATA }},
      body: JSON.stringify(payload),
    }});
    const data = await res.json();
    showToast(data.message || data.error || (res.ok ? "Done" : "Failed"));
    if (res.ok && data.ok) await bootstrap(false);
  }} catch (err) {{
    showToast("Network error: " + err.message);
  }} finally {{
    if (btnEl) btnEl.disabled = false;
  }}
}}

function renderProgress(p) {{
  const el = document.getElementById("view-progress");
  const m = p.by_method || {{}};
  let html = `
    <div class="card">
      <div class="card-title">
        <span>🏫 School Fundraising Goal</span>
        <span>${{p.school_percent}}%</span>
      </div>
      <div style="font-size:20px;font-weight:800">${{fmtKs(p.school_total_ks)}}</div>
      <div class="prog-track"><div class="prog-fill" style="width:${{p.school_percent}}%"></div></div>
      <div style="font-size:12px;color:var(--muted)">
        Target: ${{fmtKs(p.school_goal_ks)}} • ${{esc(p.month_label)}}: <b>${{fmtKs(p.month_total_ks)}}</b> (${{p.month_confirmed_count}} verified)
      </div>
      <div class="kpi-grid">
        <div class="kpi"><small>🟦 KBZPay</small><b>${{fmtKs(m.KBZ || 0)}}</b></div>
        <div class="kpi"><small>🟨 WavePay</small><b>${{fmtKs(m.Wave || 0)}}</b></div>
        <div class="kpi"><small>🔷 NUGPay</small><b>${{fmtKs(m.NUG || 0)}}</b></div>
      </div>
    </div>
    <div class="card"><div class="card-title"><span>📚 Class Progress Bars</span></div>`;
  for (const c of (p.class_bars || [])) {{
    html += `
      <div style="margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;font-size:12.5px">
          <b>${{esc(c.class_name)}}</b>
          <span>${{fmtKs(c.amount_ks)}} (${{c.percent}}%)</span>
        </div>
        <div class="prog-track"><div class="prog-fill" style="width:${{c.percent}}%"></div></div>
      </div>`;
  }}
  html += `</div>`;
  el.innerHTML = html;
}}

function renderHistory(rows, summary) {{
  const el = document.getElementById("view-history");
  let html = `
    <div class="card">
      <div class="card-title">
        <span>🎓 My Verified Contributions</span>
        <b>${{fmtKs(summary.confirmed_total_ks)}}</b>
      </div>
      <p style="font-size:12px;color:var(--muted)">Total submissions: ${{summary.donations_count}}</p>
    </div>`;
  if (!rows.length) {{
    html += `<div class="card"><p style="color:var(--muted);font-size:13px">လှူဒါန်းမှု မှတ်တမ်း မရှိသေးပါ။ Bot တွင် "💰 လှူဒါန်းမည်" ကို နှိပ်၍ စတင်နိုင်ပါသည်။</p></div>`;
  }}
  for (const r of rows) {{
    const st = esc(r.status);
    html += `
      <div class="item-row">
        <div class="card-title" style="margin-bottom:6px">
          <span>${{esc(r.student_id)}} • ${{esc(r.class_name)}}</span>
          <span class="badge b-${{st}}">${{st}}</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted)">
          💳 ${{esc(r.method)}} | 💰 Entered: <b>${{fmtKs(r.entered_amount_ks)}}</b>
          ${{r.confirmed_amount_ks ? `| ✅ Confirmed: <b>${{fmtKs(r.confirmed_amount_ks)}}</b>` : ""}}<br/>
          🔢 TX: <code>${{esc(r.transaction_id || "-")}}</code> • 🕐 ${{esc(r.submitted_at)}}
        </div>
        ${{r.verify_url ? `<div class="ctrl-row"><a class="btn btn-ok" target="_blank" href="${{esc(r.verify_url)}}">🔍 QR Certificate Verify</a></div>` : ""}}
      </div>`;
  }}
  el.innerHTML = html;
}}

function renderCertificates(certs, summary) {{
  const el = document.getElementById("view-certs");
  let html = `
    <div class="card">
      <div class="card-title">
        <span>🏅 My Issued Certificate Records</span>
        <b>${{(summary && summary.certificates_count) || certs.length}}</b>
      </div>
      <p style="font-size:12px;color:var(--muted)">
        Official QR-verified donation certificates recorded after Finance/Admin approval.
      </p>
    </div>`;
  if (!certs || !certs.length) {{
    html += `<div class="card"><p style="color:var(--muted);font-size:13px">ဂုဏ်ပြုလက်မှတ် မှတ်တမ်း မရှိသေးပါ။ လှူဒါန်းမှု အတည်ပြုပြီးသည်နှင့် Bot မှ အလိုအလျောက် ပေးပို့ပေးပါမည် 🎓</p></div>`;
  }}
  for (const c of (certs || [])) {{
    html += `
      <div class="item-row">
        <div class="card-title" style="margin-bottom:6px">
          <span>🏅 ${{esc(c.certificate_id)}} — ${{esc(c.recipient_name)}}</span>
          <span class="badge b-Confirmed">${{fmtKs(c.amount_ks)}}</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted)">
          🎓 ${{esc(c.student_id)}} (${{esc(c.class_name)}}) • 🔢 TX: <code>${{esc(c.transaction_id || "-")}}</code><br/>
          📋 ${{esc(c.issuance_type)}} • 🕐 ${{esc(c.issued_at)}}
        </div>
        ${{c.verify_url ? `<div class="ctrl-row"><a class="btn btn-ok" target="_blank" href="${{esc(c.verify_url)}}">🔍 Verify Certificate QR</a></div>` : ""}}
      </div>`;
  }}
  el.innerHTML = html;
}}

function renderPending(list) {{
  const el = document.getElementById("view-admin-pending");
  if (!list.length) {{
    el.innerHTML = `<div class="card"><p style="color:var(--muted)">🎉 စိစစ်ရန် ကျန်ရှိသော အလှူ မရှိတော့ပါ။</p></div>`;
    return;
  }}
  el.innerHTML = list.map((p, idx) => `
    <div class="item-row">
      <div class="card-title">
        <span>Row #${{p.row_num}} — ${{esc(p.student_id)}} (${{esc(p.class_name)}})</span>
        <span class="badge b-Pending">Pending</span>
      </div>
      <div class="split-grid">
        <div class="ss-frame" onclick="openLb(this.querySelector('img').src)">
          <img id="p-img-${{idx}}" alt="Receipt" src="" />
          <span style="position:absolute;bottom:6px;right:8px;font-size:11px;background:rgba(0,0,0,.65);padding:2px 7px;border-radius:8px">🔍 Tap to Zoom</span>
        </div>
        <div>
          <table class="meta-table">
            <tr><td>Reliability</td><td><b>${{esc(p.amount_match || "Check Manually")}}</b></td></tr>
            <tr><td>Method</td><td><b>${{esc(p.method)}}</b></td></tr>
            <tr><td>TX ID</td><td><code>${{esc(p.transaction_id || "-")}}</code></td></tr>
            <tr><td>Student Amount</td><td><b>${{fmtKs(p.entered_amount_ks)}}</b></td></tr>
            <tr><td>OCR Detected</td><td><b>${{p.ss_amount_ks ? fmtKs(p.ss_amount_ks) : "Unreadable"}}</b></td></tr>
            <tr><td>SS Time</td><td><b>${{esc(p.date_time || "-")}}</b></td></tr>
            <tr><td>Sent Time</td><td>${{esc(p.submitted_at || "-")}}</td></tr>
            <tr><td>From → To</td><td>${{esc(p.from_account || "-")}} → ${{esc(p.to_account || "-")}}</td></tr>
            <tr><td>Submitted By</td><td>${{esc(p.submitted_by)}}</td></tr>
          </table>
          <div class="ctrl-row">
            <input type="number" id="amt-${{p.row_num}}" value="${{p.entered_amount_ks}}" min="100" step="100" />
            <button class="btn btn-ok" onclick="postAction({{action:'confirm_donation',row_num:${{p.row_num}},custom_amount:document.getElementById('amt-${{p.row_num}}').value}}, this)">✅ 1-Tap Confirm</button>
            <button class="btn btn-bad" onclick="postAction({{action:'reject_donation',row_num:${{p.row_num}}}}, this)">❌ Reject</button>
          </div>
        </div>
      </div>
    </div>
  `).join("");
  list.forEach((p, idx) => {{
    const img = document.getElementById(`p-img-${{idx}}`);
    if (img && (p.drive_file_id || p.screenshot_link)) {{
      loadProxyImg(img, "drive", p.drive_file_id || p.screenshot_link);
    }}
  }});
}}

function renderReports(list) {{
  const el = document.getElementById("view-admin-reports");
  if (!list.length) {{
    el.innerHTML = `<div class="card"><p style="color:var(--muted)">✅ လက်ရှိ သတင်းပို့ချက် မရှိပါ။</p></div>`;
    return;
  }}
  el.innerHTML = list.map((r, idx) => {{
    const isPend = r.status.toLowerCase() === "pending";
    const bCls = r.status.startsWith("Auto") || r.status.startsWith("Deleted") ? "Removed" : r.status.split(" ")[0];
    return `
      <div class="item-row">
        <div class="card-title">
          <span>🚨 ${{esc(r.report_id)}} — ${{esc(r.chat_title)}} (${{esc(r.category || "-")}})</span>
          <span class="badge b-${{esc(bCls)}}">${{esc(r.status)}}</span>
        </div>
        <div class="split-grid">
          <div class="ss-frame" style="min-height:150px" onclick="const i=this.querySelector('img');if(i.classList.contains('blur-media')){{i.classList.remove('blur-media')}}else{{openLb(i.src)}}">
            <img id="r-img-${{idx}}" class="blur-media" alt="Flagged Media" src="" />
            <span style="position:absolute;bottom:6px;right:8px;font-size:11px;background:rgba(0,0,0,.7);padding:2px 7px;border-radius:8px">👁️ Tap to Unblur / Zoom</span>
          </div>
          <div>
            <table class="meta-table">
              <tr><td>Sender</td><td>${{esc(r.sender_name)}}</td></tr>
              <tr><td>Media Type</td><td><code>${{esc(r.media_type)}}</code></td></tr>
              <tr><td>Detector</td><td><code>${{esc(r.detector_tier)}}</code></td></tr>
              <tr><td>Reason</td><td>${{esc(r.reason)}}</td></tr>
              <tr><td>Time</td><td><code>${{esc(r.timestamp)}}</code></td></tr>
              ${{r.reviewed_by ? `<tr><td>Reviewed By</td><td>${{esc(r.reviewed_by)}}</td></tr>` : ""}}
            </table>
            ${{isPend ? `
              <div class="ctrl-row">
                <button class="btn btn-bad" onclick="postAction({{action:'delete_report_media',report_id:'${{esc(r.report_id)}}'}}, this)">🗑️ Approve & Delete</button>
                <button class="btn btn-ghost" onclick="postAction({{action:'dismiss_report',report_id:'${{esc(r.report_id)}}'}}, this)">✅ Dismiss (Safe)</button>
              </div>
            ` : ""}}
          </div>
        </div>
      </div>`;
  }}).join("");
  list.forEach((r, idx) => {{
    const img = document.getElementById(`r-img-${{idx}}`);
    if (img && r.media_file_id) loadProxyImg(img, "tg", r.media_file_id);
  }});
}}

async function bootstrap(allowSwitch = true) {{
  if (!INIT_DATA) {{
    document.getElementById("user-sub").textContent = "Open inside @khantsschoolassistantbot to sign in securely.";
    document.getElementById("kv-badge").textContent = "🔒 Telegram Auth";
    document.getElementById("view-progress").innerHTML = `
      <div class="card">
        <div class="card-title"><span>🔐 Secure Telegram Mini App</span></div>
        <p style="font-size:13px;color:var(--muted)">
          This dashboard verifies your identity via Telegram <code>initData</code> HMAC-SHA256.
          Please tap <b>📱 Dashboard (Mini App)</b> or <b>📱 Admin WebApp</b> inside the bot chat.
        </p>
      </div>`;
    return;
  }}
  const res = await fetch("/api/webapp?action=bootstrap", {{
    headers: {{ "X-Telegram-Init-Data": INIT_DATA }}
  }});
  const data = await res.json();
  if (!res.ok || !data.ok) {{
    document.getElementById("user-sub").textContent = data.error || "Unauthorized";
    document.getElementById("kv-badge").textContent = "⛔ Auth Error";
    return;
  }}
  STATE = data;
  document.getElementById("user-sub").textContent =
    `${{data.viewer.name}} • ${{esc(data.viewer.role || "Student / Parent")}}`;
  document.getElementById("kv-badge").textContent =
    data.system.distributed_kv ? "⚡ Redis KV" : "💾 Fallback State";

  renderProgress(data.progress);
  renderHistory(data.my_donations, data.my_summary);
  renderCertificates(data.my_certificates || [], data.my_summary);

  const pb = document.getElementById("tab-admin-pending");
  const rb = document.getElementById("tab-admin-reports");
  if (data.viewer.can_finance) {{
    pb.style.display = "inline-block";
    pb.textContent = `⏳ Approve (${{(data.pending_donations || []).length}})`;
    renderPending(data.pending_donations || []);
  }}
  if (data.viewer.can_groups) {{
    const openRep = (data.safety_reports || []).filter(r => r.status.toLowerCase() === "pending").length;
    rb.style.display = "inline-block";
    rb.textContent = `🚨 Reports (${{openRep}})`;
    renderReports(data.safety_reports || []);
  }}
  if (allowSwitch && INITIAL_MODE === "admin") {{
    if (data.viewer.can_finance) switchTab("admin-pending");
    else if (data.viewer.can_groups) switchTab("admin-reports");
  }}
}}

bootstrap();
</script>
</body>
</html>"""


class handler(BaseHTTPRequestHandler):
    def _send(self, status: int, ctype: str, body: bytes | str):
        payload = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _auth_from_request(self, qs: dict) -> dict | None:
        raw_init = (
            self.headers.get("X-Telegram-Init-Data", "").strip()
            or (qs.get("initData", [""])[0] if qs else "").strip()
        )
        return verify_telegram_init_data(raw_init)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        action = (qs.get("action", [""])[0] or "").strip()

        if not action:
            mode = (qs.get("mode", [""])[0] or "").strip()
            self._send(200, "text/html; charset=utf-8", render_webapp_html(mode))
            return

        auth = self._auth_from_request(qs)
        if not auth:
            self._send(
                403,
                "application/json; charset=utf-8",
                json.dumps({"ok": False, "error": "Invalid or missing Telegram initData"}),
            )
            return

        if action == "bootstrap":
            try:
                payload = build_bootstrap_payload(auth)
                self._send(200, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False))
            except Exception as e:
                self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(e)}))
            return

        if action == "proxy_image":
            kind = (qs.get("kind", [""])[0] or "").strip()
            ref = (qs.get("ref", [""])[0] or "").strip()
            uid = int(auth["user_id"])
            allowed = (
                security.can_manage_finance(uid) if kind == "drive"
                else security.can_manage_groups(uid) if kind == "tg"
                else security.is_admin(uid)
            )
            if not allowed:
                self._send(403, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "Insufficient role for image access"}))
                return
            raw, mime = _fetch_proxy_image(kind, ref)
            if not raw:
                self._send(404, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "Image unavailable"}))
                return
            self._send(200, mime or "image/jpeg", raw)
            return

        self._send(400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "Unknown action"}))

    def do_POST(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        auth = self._auth_from_request(qs)
        if not auth:
            self._send(
                403,
                "application/json; charset=utf-8",
                json.dumps({"ok": False, "error": "Invalid or missing Telegram initData"}),
            )
            return

        try:
            clen = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(clen) if clen > 0 else b"{}"
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            self._send(400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "Invalid JSON body"}))
            return

        status, resp = handle_webapp_action(auth, body if isinstance(body, dict) else {})
        self._send(status, "application/json; charset=utf-8", json.dumps(resp, ensure_ascii=False))

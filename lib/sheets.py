"""
lib/sheets.py — Google Sheets integration for the school donation & safety bot.

Sheet Tabs:
  "Donations"           — master start-to-end ledger (all donations + approval status)
  "Admins"              — authorized admin users & roles
  "YYYY Month"          — automatic monthly sheet (e.g. "2026 December") with summary totals
  "Payment Accounts"    — class -> KBZ/Wave/NUG account mapping
  "Settings"            — configurable bot messages & banned words
  "Users"               — tracks all user IDs for broadcast
  "Monitored Chats"     — groups & channels protected by the K-12 guard
  "Moderation Settings" — per-chat / GLOBAL K-12 security policy overrides
  "Moderation Logs"     — audit trail of deleted links, harassment, NSFW media

Donations columns (A-R):
  A (1):  Submitted At (MMT timestamp)
  B (2):  Student ID
  C (3):  Class (Grade)
  D (4):  Payment Method (KBZ / Wave / NUG)
  E (5):  Entered Amount (Ks)
  F (6):  SS Amount (Ks)
  G (7):  Transaction Date & Time (from SS)
  H (8):  From Account (sender, from SS)
  I (9):  To Account (recipient, from SS)
  J (10): Transaction ID (from SS)
  K (11): Screenshot Link (Drive URL)
  L (12): Submitted By (Telegram @username or first name)
  M (13): Telegram User ID
  N (14): Amount Match
  O (15): Status (Pending / Confirmed / Rejected)
  P (16): Confirmed Amount (Ks)
  Q (17): Confirmed By
  R (18): Confirmed At
"""

import json
import re
import time
import gspread
from google.oauth2 import service_account
from datetime import datetime, timezone, timedelta
from lib import config

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]

_MMT_TZ = timezone(timedelta(hours=6, minutes=30))

_DONATIONS_SHEET = "Donations"
_ADMINS_SHEET = "Admins"
_ACCOUNTS_SHEET = "Payment Accounts"
_SETTINGS_SHEET = "Settings"
_USERS_SHEET = "Users"
_CHATS_SHEET = "Monitored Chats"
_MOD_SETTINGS_SHEET = "Moderation Settings"
_MOD_LOGS_SHEET = "Moderation Logs"
_ADMIN_LOGS_SHEET = "Admin Logs"
_SAFETY_REPORTS_SHEET = "Safety Reports"
_RECEIPT_HASHES_SHEET = "Receipt Hashes"
_STUDENTS_SHEET = "Students"
_CERTIFICATES_SHEET = "Certificate Records"

_SETTINGS_TTL = 0.25
_MOD_SETTINGS_TTL = 0.5
_ADMINS_TTL = 0.5
_ACCOUNTS_TTL = 0.25
_META_TTL = 6.0

_client: gspread.Client | None = None
_spreadsheet: gspread.Spreadsheet | None = None
_settings_cache: dict | None = None
_settings_cache_ts: float = 0.0
_accounts_cache: list[dict] | None = None
_accounts_cache_ts: float = 0.0
_sheet_meta_cache: tuple[int, float, dict] | None = None
_dirty_chart_sids: set[int] = set()
_worksheet_cache: dict[tuple[int, str], tuple[float, gspread.Worksheet]] = {}
_WORKSHEET_TTL = 30.0
_batch_rows_cache: dict[str, list[list[str]]] | None = None
_donations_header_checked: bool = False
_known_chats_cache: dict[str, tuple[str, str, str]] = {}
_mod_settings_cache: dict[str, tuple[float, dict]] = {}
_sheet_admin_ids_cache: set[int] | None = None
_sheet_admin_roles_cache: dict[int, str] | None = None
_sheet_admin_cache_ts: float = 0.0
_ensured_month_tabs: set[str] = set()

_DONATIONS_HEADERS = [
    "Submitted At",
    "Student ID",
    "Class",
    "Payment Method",
    "Entered Amount (Ks)",
    "SS Amount (Ks)",
    "Transaction Date & Time",
    "From Account",
    "To Account",
    "Transaction ID",
    "Screenshot Link",
    "Submitted By",
    "Telegram User ID",
    "Amount Match",
    "Status",
    "Confirmed Amount (Ks)",
    "Confirmed By",
    "Confirmed At",
]

_ADMINS_HEADERS = [
    "Admin User ID",
    "Full Name",
    "Username",
    "Role",
    "Status",
    "Added At",
    "Added By",
    "Notes",
]

_MOD_SETTINGS_HEADERS = [
    "Chat ID",
    "Links Admin Only",
    "Harassment Proof",
    "Nude Proof",
    "Media Lock",
    "Auto Mute Strikes",
    "Warn In Chat",
    "Updated At",
    "Homework Mode",
]

_CHATS_HEADERS = ["Chat ID", "Title", "Type", "Status", "Updated At", "Category"]
_USERS_HEADERS = ["User ID", "Username", "First Seen", "Session State"]
_SETTINGS_HEADERS = ["Key", "Value"]
_MOD_LOGS_HEADERS = [
    "Timestamp",
    "Chat ID",
    "Chat Title",
    "User ID",
    "Username",
    "Category",
    "Action",
    "Reason",
    "Snippet",
]
_ADMIN_LOGS_HEADERS = [
    "Timestamp",
    "Admin ID",
    "Admin Name",
    "Action",
    "Target",
    "Details",
    "Result",
]
_SAFETY_REPORTS_HEADERS = [
    "Report ID",
    "Timestamp",
    "Chat ID",
    "Chat Title",
    "Category",
    "User ID",
    "Username",
    "Message ID",
    "Media Type",
    "File ID",
    "Image Hash",
    "Reason",
    "Status",
    "Reviewed By",
    "Reviewed At",
]
_RECEIPT_HASHES_HEADERS = [
    "Timestamp",
    "Student ID",
    "Transaction ID",
    "Full dHash",
    "Center dHash",
    "Editor Flags",
    "Telegram User ID",
]
_STUDENTS_HEADERS = [
    "Student ID",
    "Class",
    "Telegram User ID",
    "Full Name",
    "Username",
    "Confirmed Donations",
    "Pending Count",
    "Total Confirmed (Ks)",
    "Certificates Issued",
    "Last Donation At",
    "Latest TX ID",
]
_CERTIFICATES_HEADERS = [
    "Certificate ID",
    "Issued At",
    "Student ID",
    "Class",
    "Recipient Name",
    "Confirmed Amount (Ks)",
    "Transaction ID",
    "Telegram User ID",
    "Issuance Type",
    "Issued By",
    "Verify Signature",
    "Verify URL",
]

CHAT_CATEGORIES = ("Primary", "Middle", "High", "Schoolwide", "Teachers", "Homework")

DEFAULT_MOD_SETTINGS = {
    "links_admin_only": True,
    "harassment_proof": True,
    "nude_proof": True,
    "media_lock": False,
    "auto_mute_strikes": config.MOD_AUTO_MUTE_STRIKES,
    "warn_in_chat": True,
    "homework_mode": True,
}


def clear_caches():
    """Reset in-memory caches (useful for tests or immediate config reload)."""
    global _settings_cache, _settings_cache_ts, _donations_header_checked
    global _sheet_admin_ids_cache, _sheet_admin_roles_cache, _sheet_admin_cache_ts
    global _accounts_cache, _accounts_cache_ts, _sheet_meta_cache
    _settings_cache = None
    _settings_cache_ts = 0.0
    _accounts_cache = None
    _accounts_cache_ts = 0.0
    _sheet_meta_cache = None
    _dirty_chart_sids.clear()
    _worksheet_cache.clear()
    _donations_header_checked = False
    _known_chats_cache.clear()
    _mod_settings_cache.clear()
    _sheet_admin_ids_cache = None
    _sheet_admin_roles_cache = None
    _sheet_admin_cache_ts = 0.0
    _ensured_month_tabs.clear()


def refresh_live_caches(force_reload: bool = True) -> dict:
    """Clear all in-memory sheet caches in <1ms and optionally warm Accounts/Settings/Admins."""
    t0 = time.perf_counter()
    clear_caches()
    cache_clear_ms = round((time.perf_counter() - t0) * 1000, 3)
    result: dict = {"cleared": True, "cache_clear_ms": cache_clear_ms}
    if force_reload:
        accs = get_all_accounts(force_refresh=True)
        settings = get_settings(force_refresh=True)
        admins = get_admins(active_only=True)
        result.update(
            {
                "accounts_count": len(accs),
                "settings_count": len(settings),
                "admins_count": len(admins),
            }
        )
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return result


def _mmt_now() -> datetime:
    return datetime.now(_MMT_TZ)


def _get_spreadsheet() -> gspread.Spreadsheet:
    global _client, _spreadsheet
    if _spreadsheet is None:
        creds = service_account.Credentials.from_service_account_info(
            config.SERVICE_ACCOUNT_INFO, scopes=_SCOPES
        )
        _client = gspread.authorize(creds)
        _spreadsheet = _client.open_by_key(config.GOOGLE_SPREADSHEET_ID)
    return _spreadsheet


def _preload_worksheets(ss: gspread.Spreadsheet) -> dict[str, gspread.Worksheet]:
    """Load all existing worksheet handles in a single API call and populate _worksheet_cache."""
    now = time.time()
    ss_key = id(ss)
    out: dict[str, gspread.Worksheet] = {}
    try:
        for ws in ss.worksheets():
            _worksheet_cache[(ss_key, ws.title)] = (now, ws)
            out[ws.title] = ws
    except Exception:
        pass
    return out


def get_sheet(name: str) -> gspread.Worksheet:
    ss = _get_spreadsheet()
    key = (id(ss), name)
    now = time.time()
    cached = _worksheet_cache.get(key)
    if cached and (now - cached[0]) < _WORKSHEET_TTL:
        return cached[1]
    ws = ss.worksheet(name)
    _worksheet_cache[key] = (now, ws)
    return ws


def _ensure_tab(name: str, headers: list[str]) -> gspread.Worksheet:
    """Create a sheet tab with headers if it doesn't exist, reusing _worksheet_cache."""
    ss = _get_spreadsheet()
    key = (id(ss), name)
    now = time.time()
    cached = _worksheet_cache.get(key)
    if cached and (now - cached[0]) < _WORKSHEET_TTL:
        return cached[1]
    try:
        ws = ss.worksheet(name)
    except gspread.WorksheetNotFound:
        ws = ss.add_worksheet(title=name, rows=1000, cols=max(len(headers), 4))
        ws.append_row(headers, value_input_option="USER_ENTERED")
        if _batch_rows_cache is not None:
            _batch_rows_cache[name] = [[str(h) for h in headers]]
    _worksheet_cache[key] = (now, ws)
    return ws


# Ordered list of supported payment methods and their column names
_METHODS = ["KBZ", "Wave", "NUG"]
_ACCOUNTS_HEADERS = [
    "Class",
    "KBZ Name",
    "KBZ Number",
    "Wave Name",
    "Wave Number",
    "NUG Name",
    "NUG Number",
    "Active",
]


def _prefetch_batch_rows(ss: gspread.Spreadsheet, tab_names: list[str]):
    """Read multiple worksheets in ONE Google Sheets values_batch_get call (falls back cleanly if mocked)."""
    global _batch_rows_cache
    if not hasattr(ss, "values_batch_get") or not tab_names:
        return
    try:
        ranges = [f"'{t}'!A:R" for t in tab_names]
        resp = ss.values_batch_get(ranges, params={"valueRenderOption": "FORMATTED_VALUE"})
        cache: dict[str, list[list[str]]] = {}
        for tab_name, vr in zip(tab_names, resp.get("valueRanges", [])):
            cache[tab_name] = vr.get("values", [])
        if cache:
            _batch_rows_cache = cache
    except Exception:
        pass


def _read_table(
    ws: gspread.Worksheet,
    anchor_header: str,
    default_headers: list[str],
) -> tuple[int, list[str], list[list[str]]]:
    """
    Find the table header row whose first column equals `anchor_header`.
    Supports BOTH decorated banner+summary sheets (header at row 6-10)
    and plain/test sheets (header at row 1).
    Returns: (1based_header_row_num, headers_list, all_rows)
    """
    title = getattr(ws, "title", None)
    if _batch_rows_cache is not None and title in _batch_rows_cache:
        all_rows = [list(r) for r in _batch_rows_cache[title]]
    else:
        all_rows = ws.get_all_values()
    if not all_rows:
        return 1, list(default_headers), []
    target = anchor_header.strip().lower()
    for idx, r in enumerate(all_rows[:60]):
        if r and str(r[0]).strip().lower() == target:
            return idx + 1, [str(h).strip() for h in r], all_rows
    return 1, [str(h).strip() for h in all_rows[0]], all_rows


def _table_records(
    ws: gspread.Worksheet,
    anchor_header: str,
    default_headers: list[str],
) -> list[dict]:
    """Return list of dicts for data rows underneath `anchor_header`."""
    hdr_row, headers, all_rows = _read_table(ws, anchor_header, default_headers)
    out = []
    for row in all_rows[hdr_row:]:
        if not any(str(c).strip() for c in row):
            continue
        rec = {}
        for i, h in enumerate(headers):
            if h:
                rec[h] = row[i] if i < len(row) else ""
        out.append(rec)
    return out


def setup_sheets() -> dict:
    """Ensure all required tabs, upgraded headers, Admins tab, monthly sheets, and uniform decoration exist."""
    global _batch_rows_cache
    ss = _get_spreadsheet()
    existing_map = _preload_worksheets(ss)
    core_tabs = [
        (_DONATIONS_SHEET, _DONATIONS_HEADERS),
        (_ADMINS_SHEET, _ADMINS_HEADERS),
        (_ACCOUNTS_SHEET, _ACCOUNTS_HEADERS),
        (_SETTINGS_SHEET, _SETTINGS_HEADERS),
        (_USERS_SHEET, _USERS_HEADERS),
        (_CHATS_SHEET, _CHATS_HEADERS),
        (_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS),
        (_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS),
        (_ADMIN_LOGS_SHEET, _ADMIN_LOGS_HEADERS),
        (_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS),
        (_RECEIPT_HASHES_SHEET, _RECEIPT_HASHES_HEADERS),
        (_STUDENTS_SHEET, _STUDENTS_HEADERS),
        (_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS),
    ]
    for t_name, t_hdrs in core_tabs:
        _ensure_tab(t_name, t_hdrs)

    # Remove default empty Sheet1 tab if present
    if "Sheet1" in existing_map or not existing_map:
        try:
            ws_blank = existing_map.get("Sheet1") or ss.worksheet("Sheet1")
            if len(ss.worksheets()) > 1:
                vals = ws_blank.get_all_values()
                if not vals or not any(any(str(c).strip() for c in r) for r in vals):
                    ss.del_worksheet(ws_blank)
                    _worksheet_cache.pop((id(ss), "Sheet1"), None)
        except Exception:
            pass

    sync_res: dict = {"decorated": [], "synced_months": [], "synced_annuals": []}
    try:
        try:
            seed_env_admins()
        except Exception as e:
            print(f"[sheets] seed_env_admins skipped: {e}")
        _prefetch_batch_rows(ss, [t_name for t_name, _ in core_tabs])
        ws_don = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws_don)
        try:
            sync_res = _sync_and_decorate_internal(ss=ss, skip_preload=True)
        except Exception as e:
            print(f"[sheets] decorate_all_sheets skipped: {e}")
    finally:
        _batch_rows_cache = None
    return sync_res


def _col_letter(n: int) -> str:
    """Convert 1-based column index to Excel/Sheets column letters (1->A, 18->R)."""
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _ensure_donations_n_header(ws: gspread.Worksheet):
    """Upgrade legacy Donations headers (13 or 14 cols) to full 18-col A-R verification schema."""
    global _donations_header_checked
    if _donations_header_checked:
        return
    try:
        hdr_row, hdr, _ = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        target_len = len(_DONATIONS_HEADERS)
        if len(hdr) < target_len:
            if getattr(ws, "col_count", target_len) < target_len:
                ws.add_cols(target_len - ws.col_count)
            for idx in range(len(hdr) + 1, target_len + 1):
                ws.update_cell(hdr_row, idx, _DONATIONS_HEADERS[idx - 1])
        _donations_header_checked = True
    except Exception as e:
        print(f"[sheets] _ensure_donations_n_header skipped: {e}")


# ─── Donations & Pending Verification ─────────────────────────────────────────


def _clean_int_str(raw) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return digits or "0"


def _row_to_donation_dict(
    headers: list[str], row: list[str], row_num: int | None = None
) -> dict:
    rec = {}
    for i, h in enumerate(headers):
        rec[h] = row[i] if i < len(row) else ""
    # Legacy rows (pre-15 columns) with blank Status count as Confirmed unless marked Pending/Rejected
    if not str(rec.get("Status", "")).strip():
        rec["Status"] = "Confirmed"
    if (
        not str(rec.get("Confirmed Amount (Ks)", "")).strip()
        and rec["Status"] == "Confirmed"
    ):
        rec["Confirmed Amount (Ks)"] = rec.get("Entered Amount (Ks)", "") or rec.get(
            "SS Amount (Ks)", ""
        )
    if row_num is not None:
        rec["row_num"] = row_num
    return rec


def append_donation(
    student_id: str,
    class_name: str,
    method: str,
    entered_amount: str,
    ss_amount: str,
    date_time: str,
    from_account: str,
    to_account: str,
    transaction_id: str,
    screenshot_link: str,
    submitted_by: str,
    user_id: int,
    status: str = "Pending",
    confirmed_amount: str = "",
    confirmed_by: str = "",
    confirmed_at: str = "",
    submitted_at: str | None = None,
    match_note: str = "",
) -> bool:
    """Append one donation row (18 columns A-R) to Donations and sync its monthly sheet."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        now_mmt = _mmt_now()
        sub_ts = submitted_at or now_mmt.strftime("%Y-%m-%d %I:%M:%S %p MMT")

        match_msg = (match_note or "").strip() or (
            "ပမာဏ ကိုက်ညီပါသည်။"
            if str(entered_amount).strip() == str(ss_amount).strip()
            else "ပမာဏ မကိုက်ညီသဖြင့် Admin မှ စစ်ဆေးရန် လိုအပ်ပါသည်။"
        )

        final_conf_amt = confirmed_amount
        if status == "Confirmed" and not final_conf_amt:
            final_conf_amt = entered_amount

        row = [
            sub_ts,
            student_id,
            class_name,
            method,
            entered_amount,
            ss_amount,
            date_time,
            from_account,
            to_account,
            transaction_id,
            screenshot_link,
            submitted_by,
            str(user_id),
            match_msg,
            status,
            final_conf_amt,
            confirmed_by,
            confirmed_at,
        ]
        ws.append_row(row, value_input_option="USER_ENTERED")
        ym = _parse_donation_year_month(sub_ts)
        if ym:
            sync_month_sheet(ym[0], ym[1])
        else:
            ensure_current_month_sheet()
        try:
            sync_students_sheet()
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"[sheets] append_donation failed: {e}")
        return False


def is_duplicate_transaction(transaction_id: str, student_id: str) -> bool:
    """Returns True if a non-rejected TX ID already exists for the SAME Student ID."""
    if not transaction_id:
        return False
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return False
        sid_idx = headers.index("Student ID") if "Student ID" in headers else 1
        tx_idx = headers.index("Transaction ID") if "Transaction ID" in headers else 9
        st_idx = headers.index("Status") if "Status" in headers else 14

        target_tx = transaction_id.strip()
        target_sid = student_id.strip()
        for row in rows[hdr_row:]:
            s_id = row[sid_idx].strip() if len(row) > sid_idx else ""
            t_id = row[tx_idx].strip() if len(row) > tx_idx else ""
            st_val = (row[st_idx].strip() if len(row) > st_idx else "").lower()
            if st_val == "rejected":
                continue
            if t_id == target_tx and s_id == target_sid:
                return True
        return False
    except Exception as e:
        print(f"[sheets] is_duplicate_transaction failed: {e}")
        return False


def get_pending_donations() -> list[dict]:
    """Return all Pending donation records from master Donations sheet (oldest first)."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return []
        pending = []
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if not any(str(c).strip() for c in row):
                continue
            rec = _row_to_donation_dict(headers, row, row_num=idx)
            if str(rec.get("Status", "")).strip().lower() == "pending":
                pending.append(rec)
        return pending
    except Exception as e:
        print(f"[sheets] get_pending_donations failed: {e}")
        return []


def get_donations_by_user(user_id: int) -> list[dict]:
    """Return all donation records belonging to Telegram `user_id` (newest first)."""
    if not user_id:
        return []
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return []
        uid_s = str(user_id).strip()
        mine: list[dict] = []
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if not any(str(c).strip() for c in row):
                continue
            rec = _row_to_donation_dict(headers, row, row_num=idx)
            if str(rec.get("Telegram User ID", "")).strip() == uid_s:
                mine.append(rec)
        return mine[::-1]
    except Exception as e:
        print(f"[sheets] get_donations_by_user({user_id}) failed: {e}")
        return []


def get_donation_by_row(row_num: int) -> dict | None:
    """Return single Donations record for 1-based sheet row_num, or None."""
    if row_num < 2:
        return None
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if row_num <= hdr_row or row_num > len(rows):
            return None
        row = rows[row_num - 1]
        if not any(str(c).strip() for c in row):
            return None
        return _row_to_donation_dict(headers, row, row_num=row_num)
    except Exception as e:
        print(f"[sheets] get_donation_by_row({row_num}) failed: {e}")
        return None


def confirm_donation(
    row_num: int,
    admin_label: str,
    confirmed_amount: str | None = None,
) -> dict | None:
    """Mark a Donations row Confirmed, set confirmed amount/admin/timestamp, and sync its monthly sheet."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if row_num <= hdr_row or row_num > len(rows):
            return None
        row = list(rows[row_num - 1])
        while len(row) < len(_DONATIONS_HEADERS):
            row.append("")

        rec = _row_to_donation_dict(headers, row, row_num=row_num)
        final_amt = _clean_int_str(
            confirmed_amount
            if confirmed_amount
            else (rec.get("Entered Amount (Ks)") or rec.get("SS Amount (Ks)") or "0")
        )
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")

        row[13] = f"Admin အတည်ပြုပြီး ({int(final_amt):,} Ks)"
        row[14] = "Confirmed"
        row[15] = final_amt
        row[16] = admin_label
        row[17] = now_str

        ws.update(
            values=[row],
            range_name=f"A{row_num}:R{row_num}",
            value_input_option="USER_ENTERED",
        )
        ym = _parse_donation_year_month(rec.get("Submitted At", ""))
        if ym:
            sync_month_sheet(ym[0], ym[1])
        else:
            ensure_current_month_sheet()
        try:
            sync_students_sheet()
        except Exception:
            pass
        return _row_to_donation_dict(_DONATIONS_HEADERS, row, row_num=row_num)
    except Exception as e:
        print(f"[sheets] confirm_donation({row_num}) failed: {e}")
        return None


def reject_donation(
    row_num: int,
    admin_label: str,
    reason: str = "Admin မှ ငြင်းပယ်ခဲ့သည်",
) -> dict | None:
    """Mark a Donations row Rejected and sync its monthly sheet."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if row_num <= hdr_row or row_num > len(rows):
            return None
        row = list(rows[row_num - 1])
        while len(row) < len(_DONATIONS_HEADERS):
            row.append("")

        rec = _row_to_donation_dict(headers, row, row_num=row_num)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")

        row[13] = reason[:120]
        row[14] = "Rejected"
        row[15] = "0"
        row[16] = admin_label
        row[17] = now_str

        ws.update(
            values=[row],
            range_name=f"A{row_num}:R{row_num}",
            value_input_option="USER_ENTERED",
        )
        ym = _parse_donation_year_month(rec.get("Submitted At", ""))
        if ym:
            sync_month_sheet(ym[0], ym[1])
        else:
            ensure_current_month_sheet()
        try:
            sync_students_sheet()
        except Exception:
            pass
        return _row_to_donation_dict(_DONATIONS_HEADERS, row, row_num=row_num)
    except Exception as e:
        print(f"[sheets] reject_donation({row_num}) failed: {e}")
        return None


# ─── Payment Accounts ─────────────────────────────────────────────────────────


def get_all_classes(active_only: bool = True) -> list[str]:
    """
    Returns ordered, deduplicated list of classes listed in Payment Accounts.
    Reuses get_all_accounts() 250ms micro-cache so edits appear in milliseconds
    while intra-request lookups stay instant.
    """
    try:
        records = get_all_accounts()
        classes: list[str] = []
        seen: set[str] = set()
        for r in records:
            cls = str(r.get("Class", "")).strip()
            if not cls or cls in seen:
                continue
            if active_only:
                active = str(r.get("Active", "")).strip().upper()
                if active not in ("TRUE", "YES", "1", "✓"):
                    continue
                has_method = any(
                    str(r.get(f"{m} Number", "")).strip() for m in _METHODS
                ) or bool(str(r.get("Account Number", "")).strip())
                if not has_method:
                    continue
            seen.add(cls)
            classes.append(cls)
        return classes
    except Exception as e:
        print(f"[sheets] get_all_classes failed: {e}")
        return []


def _row_for_class(class_name: str) -> dict | None:
    """Return the single sheet row dict for a given class via the 250ms account micro-cache."""
    try:
        records = get_all_accounts()
        target = class_name.strip()
        for r in records:
            if str(r.get("Class", "")).strip() == target:
                return r
        return None
    except Exception as e:
        print(f"[sheets] _row_for_class failed: {e}")
        return None


def get_methods_for_class(class_name: str) -> list[str]:
    """
    Returns active methods for a class from the single-row layout.
    Checks KBZ Number, Wave Number, NUG Number columns.
    """
    row = _row_for_class(class_name)
    if not row:
        return []
    active = str(row.get("Active", "")).upper()
    if active not in ("TRUE", "YES", "1", "✓"):
        return []
    methods = []
    for m in _METHODS:
        num = str(row.get(f"{m} Number", "")).strip()
        if num:
            methods.append(m)
    return methods


def get_payment_account(class_name: str, method: str) -> dict | None:
    """
    Returns account info for a given class and method.
    Reads from single-row layout: {Method} Name / {Method} Number columns.
    """
    row = _row_for_class(class_name)
    if not row:
        return None
    active = str(row.get("Active", "")).upper()
    if active not in ("TRUE", "YES", "1", "✓"):
        return None
    m = method.strip()
    name = str(row.get(f"{m} Name", "")).strip()
    number = str(row.get(f"{m} Number", "")).strip()
    if not number:
        return None
    return {
        "class": class_name,
        "method": m,
        "account_name": name,
        "account_number": number,
    }


def get_all_accounts(force_refresh: bool = False) -> list[dict]:
    """Returns all payment account rows (for admin /accounts command), with short cache to avoid quota spikes."""
    global _accounts_cache, _accounts_cache_ts
    now = time.time()
    if (
        not force_refresh
        and _accounts_cache is not None
        and (now - _accounts_cache_ts) < _ACCOUNTS_TTL
    ):
        return _accounts_cache
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        recs = _table_records(ws, "Class", _ACCOUNTS_HEADERS)
        _accounts_cache = recs
        _accounts_cache_ts = now
        return recs
    except Exception as e:
        print(f"[sheets] get_all_accounts failed: {e}")
        return _accounts_cache or []


# ─── Settings ─────────────────────────────────────────────────────────────────


def get_settings(force_refresh: bool = False) -> dict:
    """
    Reads the Settings tab and returns a dict of {key: value}.
    Cached with a short TTL. Returns {} on failure.
    """
    global _settings_cache, _settings_cache_ts
    now = time.time()
    if (
        not force_refresh
        and _settings_cache is not None
        and (now - _settings_cache_ts) < _SETTINGS_TTL
    ):
        return _settings_cache
    try:
        ws = get_sheet(_SETTINGS_SHEET)
        records = _table_records(ws, "Key", _SETTINGS_HEADERS)
        _settings_cache = {
            str(r.get("Key", "")).strip(): str(r.get("Value", "")).strip()
            for r in records
            if r.get("Key")
        }
        _settings_cache_ts = now
        return _settings_cache
    except Exception as e:
        print(f"[sheets] get_settings failed: {e}")
        return _settings_cache or {}


def get_setting(key: str, default: str = "") -> str:
    return get_settings().get(key, default)


def set_setting(key: str, value: str) -> bool:
    """Update or append a setting key/value in the Settings tab."""
    global _settings_cache, _settings_cache_ts
    try:
        ws = _ensure_tab(_SETTINGS_SHEET, _SETTINGS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "Key", _SETTINGS_HEADERS)
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == key.strip():
                ws.update_cell(idx, 2, value)
                _settings_cache = None
                _settings_cache_ts = 0.0
                return True
        ws.append_row([key.strip(), value], value_input_option="USER_ENTERED")
        _settings_cache = None
        _settings_cache_ts = 0.0
        return True
    except Exception as e:
        print(f"[sheets] set_setting failed: {e}")
        return False


def get_custom_banned_words() -> list[str]:
    raw = get_setting("mod_banned_words", "")
    if not raw:
        return []
    parts = [w.strip() for w in raw.replace("\n", ",").split(",")]
    return [w for w in parts if w]


def add_custom_banned_word(word: str) -> tuple[bool, list[str]]:
    w = word.strip().lower()
    if not w:
        return False, get_custom_banned_words()
    words = get_custom_banned_words()
    if w not in [x.lower() for x in words]:
        words.append(w)
        ok = set_setting("mod_banned_words", ", ".join(words))
        return ok, words
    return True, words


def remove_custom_banned_word(word: str) -> tuple[bool, list[str]]:
    w = word.strip().lower()
    words = get_custom_banned_words()
    filtered = [x for x in words if x.lower() != w]
    if len(filtered) == len(words):
        return False, words
    ok = set_setting("mod_banned_words", ", ".join(filtered))
    return ok, filtered


def get_custom_allowed_words() -> list[str]:
    raw = get_setting("mod_allowed_words", "")
    if not raw:
        return []
    parts = [w.strip() for w in raw.replace("\n", ",").split(",")]
    return [w for w in parts if w]


def add_custom_allowed_word(word: str) -> tuple[bool, list[str]]:
    w = word.strip().lower()
    if not w:
        return False, get_custom_allowed_words()
    words = get_custom_allowed_words()
    if w not in [x.lower() for x in words]:
        words.append(w)
        ok = set_setting("mod_allowed_words", ", ".join(words))
        return ok, words
    return True, words


def remove_custom_allowed_word(word: str) -> tuple[bool, list[str]]:
    w = word.strip().lower()
    words = get_custom_allowed_words()
    filtered = [x for x in words if x.lower() != w]
    if len(filtered) == len(words):
        return False, words
    ok = set_setting("mod_allowed_words", ", ".join(filtered))
    return ok, filtered


# ─── Stats ────────────────────────────────────────────────────────────────────


def _normalize_method_key(method: str) -> str:
    m = method.upper()
    if "KBZ" in m:
        return "KBZ"
    if "WAVE" in m:
        return "Wave"
    if "NUG" in m:
        return "NUG"
    return method.strip() or "Other"


def _normalize_myanmar_phone_display(val: str) -> str:
    s = str(val or "").strip()
    if len(s) == 10 and s.isdigit() and s.startswith("9"):
        return "0" + s
    return s


def _normalize_acct_match_key(val: str) -> str:
    norm = re.sub(r"[^a-z0-9]", "", _normalize_myanmar_phone_display(val).lower())
    return norm


def _method_display_name(mk: str) -> str:
    if mk == "KBZ":
        return "KBZPay"
    if mk == "Wave":
        return "WavePay"
    if mk == "NUG":
        return "NUGPay"
    return mk or "Other"


def _method_badge_prefix(mk: str) -> str:
    if mk == "KBZ":
        return "🟦"
    if mk == "Wave":
        return "🟨"
    if mk == "NUG":
        return "🔷"
    return "💳"


def _method_brand_mark(mk: str) -> str:
    """Crisp inline brand badge for Google Sheets Brand column (zero external URL #REF! prompts)."""
    if mk == "KBZ":
        return "🟦 K PAY"
    if mk == "Wave":
        return "🟨 WAVE"
    if mk == "NUG":
        return "🔷 NUG"
    return "💳 OTHER"


def _method_tile_style(m_val_upper: str) -> tuple[dict, dict] | None:
    """Solid official brand color tile (background, bold foreground) matching KBZPay/WavePay/NUGPay logos."""
    if "KBZ" in m_val_upper:
        return (
            {"red": 0.12, "green": 0.33, "blue": 0.62},
            {"red": 1.0, "green": 1.0, "blue": 1.0},
        )
    if "WAVE" in m_val_upper:
        return (
            {"red": 0.98, "green": 0.80, "blue": 0.08},
            {"red": 0.02, "green": 0.24, "blue": 0.54},
        )
    if "NUG" in m_val_upper:
        return (
            {"red": 0.11, "green": 0.31, "blue": 0.85},
            {"red": 1.0, "green": 1.0, "blue": 1.0},
        )
    return None


def _method_pill_style(m_val_upper: str) -> tuple[dict, dict] | None:
    if "KBZ" in m_val_upper:
        return (
            {"red": 0.87, "green": 0.93, "blue": 1.0},
            {"red": 0.12, "green": 0.33, "blue": 0.62},
        )
    if "WAVE" in m_val_upper:
        return (
            {"red": 1.0, "green": 0.95, "blue": 0.72},
            {"red": 0.04, "green": 0.25, "blue": 0.55},
        )
    if "NUG" in m_val_upper:
        return (
            {"red": 0.88, "green": 0.93, "blue": 1.0},
            {"red": 0.08, "green": 0.22, "blue": 0.62},
        )
    return None


def _build_accounts_lookup() -> tuple[
    dict[tuple[str, str], tuple[str, str]],
    dict[tuple[str, str], tuple[str, str]],
    list[dict],
]:
    """Build Payment Accounts lookup maps and ordered configured accounts list."""
    by_method_num: dict[tuple[str, str], tuple[str, str]] = {}
    by_class_method: dict[tuple[str, str], tuple[str, str]] = {}
    configured: list[dict] = []
    seen_cfg: set[tuple[str, str]] = set()

    try:
        accs = get_all_accounts()
        for a in accs:
            cls = str(a.get("Class", "")).strip()
            for mk in _METHODS:
                raw_num = str(a.get(f"{mk} Number", "")).strip()
                if not raw_num:
                    continue
                disp_num = _normalize_myanmar_phone_display(raw_num)
                holder = str(a.get(f"{mk} Name", "")).strip()
                norm_key = _normalize_acct_match_key(disp_num)
                if norm_key:
                    by_method_num.setdefault((mk, norm_key), (holder, disp_num))
                if cls:
                    by_class_method.setdefault((cls, mk), (holder, disp_num))
                cfg_key = (mk, norm_key or disp_num.lower())
                if cfg_key not in seen_cfg:
                    seen_cfg.add(cfg_key)
                    configured.append(
                        {
                            "method": mk,
                            "account_name": holder,
                            "account_number": disp_num,
                        }
                    )
    except Exception:
        pass

    return by_method_num, by_class_method, configured


def _resolve_donation_recipient(
    rec: dict,
    by_method_num: dict[tuple[str, str], tuple[str, str]],
    by_class_method: dict[tuple[str, str], tuple[str, str]],
) -> tuple[str, str, str]:
    """Resolve (method_key, account_holder_name, display_account_number) for one donation record."""
    mk = _normalize_method_key(str(rec.get("Payment Method", "")))
    cls = str(rec.get("Class", "")).strip()
    raw_to = str(rec.get("To Account", "")).strip()
    if raw_to:
        disp_to = _normalize_myanmar_phone_display(raw_to)
        norm_to = _normalize_acct_match_key(disp_to)
        if (mk, norm_to) in by_method_num:
            holder, canonical_num = by_method_num[(mk, norm_to)]
            return mk, holder, canonical_num
        # Also match masked numbers (trailing 4 digits) or substrings inside same method
        for (_, cand_norm), (holder, canonical_num) in by_method_num.items():
            if _ == mk and norm_to and (norm_to in cand_norm or cand_norm in norm_to):
                return mk, holder, canonical_num
        return mk, "", disp_to

    if cls and (cls, mk) in by_class_method:
        holder, canonical_num = by_class_method[(cls, mk)]
        return mk, holder, canonical_num

    return mk, "", "Unspecified"


def _summarize_accounts_from_records(
    records: list[dict], include_empty_configured: bool = False
) -> list[dict]:
    """Group donation amounts & counts by receiving account (KBZPay, WavePay, NUGPay)."""
    by_method_num, by_class_method, configured = _build_accounts_lookup()
    buckets: dict[tuple[str, str], dict] = {}
    order_rank = {"KBZ": 0, "Wave": 1, "NUG": 2}

    if include_empty_configured:
        for cfg in configured:
            mk = cfg["method"]
            num = cfg["account_number"]
            key = (mk, _normalize_acct_match_key(num) or num.lower())
            buckets[key] = {
                "method": mk,
                "account_name": cfg["account_name"],
                "account_number": num,
                "confirmed_ks": 0,
                "confirmed_count": 0,
                "pending_ks": 0,
                "pending_count": 0,
            }

    for rec in records:
        st = str(rec.get("Status", "Confirmed")).strip().lower()
        if st == "rejected":
            continue
        mk, holder, disp_num = _resolve_donation_recipient(
            rec, by_method_num, by_class_method
        )
        key = (mk, _normalize_acct_match_key(disp_num) or disp_num.lower())
        if key not in buckets:
            buckets[key] = {
                "method": mk,
                "account_name": holder,
                "account_number": disp_num,
                "confirmed_ks": 0,
                "confirmed_count": 0,
                "pending_ks": 0,
                "pending_count": 0,
            }
        elif holder and not buckets[key]["account_name"]:
            buckets[key]["account_name"] = holder

        if st == "pending":
            ent_amt = int(_clean_int_str(rec.get("Entered Amount (Ks)", "0")))
            buckets[key]["pending_ks"] += ent_amt
            buckets[key]["pending_count"] += 1
        else:
            conf_amt = int(
                _clean_int_str(
                    rec.get("Confirmed Amount (Ks)")
                    or rec.get("Entered Amount (Ks)")
                    or "0"
                )
            )
            buckets[key]["confirmed_ks"] += conf_amt
            buckets[key]["confirmed_count"] += 1

    items = list(buckets.values())
    items.sort(
        key=lambda x: (
            order_rank.get(x["method"], 9),
            -x["confirmed_ks"],
            x["account_number"],
        )
    )
    return items


def _aggregate_stats(prefix: str, key_name: str) -> dict:
    """Aggregate confirmed donation stats + per-account breakdown where Submitted At starts with prefix."""
    base = {
        key_name: prefix,
        "total_count": 0,
        "total_entered_ks": 0,
        "pending_count": 0,
        "pending_ks": 0,
        "by_class": {},
        "by_method": {"KBZ": 0, "Wave": 0, "NUG": 0},
        "by_account": [],
    }
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return base

        matched_records: list[dict] = []
        for idx, r in enumerate(rows[hdr_row:], start=hdr_row + 1):
            rec = _row_to_donation_dict(headers, r, row_num=idx)
            submitted = str(rec.get("Submitted At", ""))
            if not submitted.startswith(prefix):
                continue
            matched_records.append(rec)
            status = str(rec.get("Status", "Confirmed")).strip().lower()
            raw_ent = str(rec.get("Entered Amount (Ks)", "0")).replace(",", "")
            try:
                ent_amt = int(float(raw_ent or "0"))
            except Exception:
                ent_amt = 0

            if status == "pending":
                base["pending_count"] += 1
                base["pending_ks"] += ent_amt
                continue
            if status == "rejected":
                continue

            raw_conf = str(
                rec.get("Confirmed Amount (Ks)", "")
                or rec.get("Entered Amount (Ks)", "0")
            ).replace(",", "")
            try:
                amt = int(float(raw_conf or "0"))
            except Exception:
                amt = 0
            base["total_count"] += 1
            base["total_entered_ks"] += amt
            cls = str(rec.get("Class", "Unknown")).strip() or "Unknown"
            base["by_class"][cls] = base["by_class"].get(cls, 0) + amt
            m_key = _normalize_method_key(str(rec.get("Payment Method", "")))
            base["by_method"][m_key] = base["by_method"].get(m_key, 0) + amt

        if matched_records:
            base["by_account"] = _summarize_accounts_from_records(
                matched_records, include_empty_configured=False
            )
        return base
    except Exception as e:
        print(f"[sheets] _aggregate_stats({prefix}) failed: {e}")
        return base


def get_daily_stats(date_str: str | None = None) -> dict:
    """
    Returns donation stats for a given date (YYYY-MM-DD in MMT).
    Returns: {date, total_count, total_entered_ks, pending_count, pending_ks, by_class, by_method}
    """
    if date_str is None:
        date_str = _mmt_now().strftime("%Y-%m-%d")
    return _aggregate_stats(date_str, "date")


def get_monthly_stats(year: int | None = None, month: int | None = None) -> dict:
    """
    Returns donation stats for a given month (YYYY-MM in MMT).
    """
    now = _mmt_now()
    if year is None:
        year = now.year
    if month is None:
        month = now.month
    prefix = f"{year}-{month:02d}"
    return _aggregate_stats(prefix, "month")


# ─── Admins & Users ───────────────────────────────────────────────────────────


ADMIN_ROLES = ("Super Admin", "Admin", "Finance")


def normalize_admin_role(raw_role: str | None, default: str = "Admin") -> str:
    """Normalize an officer role into one of Super Admin, Admin, or Finance."""
    val = re.sub(r"[\s_-]+", " ", str(raw_role or "").strip()).lower()
    if not val:
        return default
    if "super" in val or "owner" in val:
        return "Super Admin"
    if any(k in val for k in ("finance", "treasurer", "accountant", "cashier")):
        return "Finance"
    if "admin" in val or "mod" in val:
        return "Admin"
    return default


def register_or_update_admin(
    user_id: int,
    full_name: str = "",
    username: str = "",
    role: str | None = None,
    status: str = "active",
    added_by: str = "system",
    notes: str = "",
) -> bool:
    """Upsert an officer record into the Admins sheet while preserving explicit Role when syncing profile."""
    global _sheet_admin_ids_cache, _sheet_admin_roles_cache, _sheet_admin_cache_ts
    uid_str = str(user_id).strip()
    if not uid_str.isdigit():
        return False
    uid_int = int(uid_str)
    default_role = "Super Admin" if uid_int in config.ADMIN_IDS else "Admin"
    try:
        ws = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "Admin User ID", _ADMINS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip() == uid_str:
                existing_role = row[3] if len(row) > 3 and row[3] else default_role
                resolved_role = (
                    normalize_admin_role(role, default=default_role)
                    if role is not None
                    else normalize_admin_role(existing_role, default=default_role)
                )
                new_row = [
                    uid_str,
                    full_name or (row[1] if len(row) > 1 else ""),
                    username or (row[2] if len(row) > 2 else ""),
                    resolved_role,
                    status or (row[4] if len(row) > 4 else "active"),
                    row[5] if len(row) > 5 and row[5] else now_str,
                    row[6] if len(row) > 6 and row[6] else added_by,
                    notes or (row[7] if len(row) > 7 else ""),
                ]
                ws.update(
                    values=[new_row],
                    range_name=f"A{idx}:H{idx}",
                    value_input_option="USER_ENTERED",
                )
                _sheet_admin_ids_cache = None
                _sheet_admin_roles_cache = None
                _sheet_admin_cache_ts = 0.0
                return True
        resolved_new_role = normalize_admin_role(role, default=default_role) if role is not None else default_role
        ws.append_row(
            [uid_str, full_name, username, resolved_new_role, status, now_str, added_by, notes],
            value_input_option="USER_ENTERED",
        )
        _sheet_admin_ids_cache = None
        _sheet_admin_roles_cache = None
        _sheet_admin_cache_ts = 0.0
        return True
    except Exception as e:
        print(f"[sheets] register_or_update_admin failed: {e}")
        return False


def deactivate_admin(user_id: int, removed_by: str = "") -> bool:
    """Deactivate an officer in the Admins Google Sheet and clear role caches."""
    global _sheet_admin_ids_cache, _sheet_admin_roles_cache, _sheet_admin_cache_ts
    uid_str = str(user_id).strip()
    if not uid_str.isdigit():
        return False
    try:
        ws = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "Admin User ID", _ADMINS_HEADERS)
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip() == uid_str:
                new_row = [
                    uid_str,
                    row[1] if len(row) > 1 else "",
                    row[2] if len(row) > 2 else "",
                    row[3] if len(row) > 3 else "Admin",
                    "inactive",
                    row[5] if len(row) > 5 else "",
                    row[6] if len(row) > 6 else "",
                    f"Removed by {removed_by}" if removed_by else (row[7] if len(row) > 7 else ""),
                ]
                ws.update(values=[new_row], range_name=f"A{idx}:H{idx}", value_input_option="USER_ENTERED")
                _sheet_admin_ids_cache = None
                _sheet_admin_roles_cache = None
                _sheet_admin_cache_ts = 0.0
                return True
    except Exception as e:
        print(f"[sheets] deactivate_admin failed: {e}")
    return False


def get_admins(active_only: bool = True) -> list[dict]:
    """Return admin records stored in the Admins sheet."""
    try:
        ws = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
        records = _table_records(ws, "Admin User ID", _ADMINS_HEADERS)
        if active_only:
            records = [
                r
                for r in records
                if str(r.get("Status", "active")).strip().lower()
                in ("active", "true", "yes", "1", "")
            ]
        return records
    except Exception as e:
        print(f"[sheets] get_admins failed: {e}")
        return []


def _get_sheet_admin_role_map() -> dict[int, str]:
    global _sheet_admin_ids_cache, _sheet_admin_roles_cache, _sheet_admin_cache_ts
    now = time.time()
    if (
        _sheet_admin_roles_cache is not None
        and (now - _sheet_admin_cache_ts) < _ADMINS_TTL
    ):
        return _sheet_admin_roles_cache
    roles: dict[int, str] = {}
    try:
        for r in get_admins(active_only=True):
            raw_id = str(r.get("Admin User ID", "")).strip()
            if raw_id.isdigit():
                roles[int(raw_id)] = normalize_admin_role(r.get("Role"), default="Admin")
    except Exception:
        pass
    _sheet_admin_roles_cache = roles
    _sheet_admin_ids_cache = set(roles.keys())
    _sheet_admin_cache_ts = now
    return roles


def _get_sheet_admin_id_set() -> set[int]:
    return set(_get_sheet_admin_role_map().keys())


def is_sheet_admin(user_id: int) -> bool:
    return user_id in _get_sheet_admin_id_set()


def get_admin_roles_map(include_env: bool = True) -> dict[int, str]:
    """Return {user_id: canonical_role} for all active Super Admin, Admin, and Finance users."""
    roles = dict(_get_sheet_admin_role_map())
    if include_env:
        for aid in config.ADMIN_IDS:
            roles[aid] = "Super Admin"
    return roles


def get_admin_role(user_id: int, include_env: bool = True) -> str | None:
    """Return 'Super Admin', 'Admin', 'Finance', or None if not an active officer."""
    if not user_id:
        return None
    if include_env and user_id in config.ADMIN_IDS:
        return "Super Admin"
    return _get_sheet_admin_role_map().get(user_id)


def get_admin_ids_by_roles(*roles: str, include_env: bool = True) -> list[int]:
    """Return sorted unique IDs whose active role matches any of *roles."""
    wanted = {normalize_admin_role(r) for r in roles}
    rmap = get_admin_roles_map(include_env=include_env)
    return sorted(uid for uid, role in rmap.items() if role in wanted)


def get_all_admin_ids(include_env: bool = True) -> list[int]:
    """Return sorted unique active admin IDs (config.ADMIN_IDS + Admins Google Sheet)."""
    return sorted(get_admin_roles_map(include_env=include_env).keys())


def seed_env_admins():
    """Ensure every admin in config.ADMIN_IDS has a row in the Admins tab."""
    user_lookup: dict[str, str] = {}
    try:
        ws_u = get_sheet(_USERS_SHEET)
        hdr_row, _, u_rows = _read_table(ws_u, "User ID", _USERS_HEADERS)
        for row in u_rows[hdr_row:]:
            if row and str(row[0]).strip().isdigit():
                user_lookup[str(row[0]).strip()] = (
                    str(row[1]).strip() if len(row) > 1 else ""
                )
    except Exception:
        pass

    for aid in config.ADMIN_IDS:
        uname = user_lookup.get(str(aid), "")
        register_or_update_admin(
            user_id=aid,
            full_name=uname or f"Admin {aid}",
            username=uname,
            role="Super Admin",
            status="active",
            added_by="ENV ADMIN_IDS",
            notes="Primary system administrator",
        )


# ─── Monthly Sheets & Automatic Rollover ("2026 December") ────────────────────


def month_tab_name(year: int | None = None, month: int | None = None) -> str:
    """Format canonical monthly tab title such as '2026 December' (MMT)."""
    now = _mmt_now()
    y = year if year is not None else now.year
    m = month if month is not None else now.month
    return datetime(y, m, 1).strftime("%Y %B")


def _parse_donation_year_month(submitted_at: str) -> tuple[int, int] | None:
    s = str(submitted_at or "").strip()
    m_iso = re.match(r"^(\d{4})-(\d{2})-\d{2}", s)
    if m_iso:
        y, m = int(m_iso.group(1)), int(m_iso.group(2))
        if 1 <= m <= 12:
            return y, m
    m_dmy = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m_dmy:
        y, m = int(m_dmy.group(3)), int(m_dmy.group(2))
        if 1 <= m <= 12:
            return y, m
    return None


def _compute_monthly_summary_from_records(
    records: list[dict], include_empty_configured: bool = True
) -> dict:
    """Calculate confirmed totals + KBZ/Wave/NUG + per-account breakdown + pending/rejected counts."""
    summary = {
        "monthly_total_ks": 0,
        "kbz_total_ks": 0,
        "wave_total_ks": 0,
        "nug_total_ks": 0,
        "confirmed_count": 0,
        "pending_count": 0,
        "pending_ks": 0,
        "rejected_count": 0,
        "by_account": _summarize_accounts_from_records(
            records, include_empty_configured=include_empty_configured
        ),
    }
    for rec in records:
        st = str(rec.get("Status", "Confirmed")).strip().lower()
        ent_amt = int(_clean_int_str(rec.get("Entered Amount (Ks)", "0")))
        if st == "pending":
            summary["pending_count"] += 1
            summary["pending_ks"] += ent_amt
            continue
        if st == "rejected":
            summary["rejected_count"] += 1
            continue
        conf_amt = int(
            _clean_int_str(
                rec.get("Confirmed Amount (Ks)")
                or rec.get("Entered Amount (Ks)")
                or "0"
            )
        )
        summary["confirmed_count"] += 1
        summary["monthly_total_ks"] += conf_amt
        mk = _normalize_method_key(str(rec.get("Payment Method", "")))
        if mk == "KBZ":
            summary["kbz_total_ks"] += conf_amt
        elif mk == "Wave":
            summary["wave_total_ks"] += conf_amt
        elif mk == "NUG":
            summary["nug_total_ks"] += conf_amt
    summary["accounts_by_provider"] = {}
    for mk in ("KBZ", "Wave", "NUG", "Other"):
        grp = [
            a
            for a in summary["by_account"]
            if (a["method"] == mk if mk != "Other" else a["method"] not in ("KBZ", "Wave", "NUG"))
        ]
        summary["accounts_by_provider"][mk] = {
            "accounts": grp,
            "account_count": len(grp),
            "confirmed_ks": sum(a["confirmed_ks"] for a in grp),
            "confirmed_count": sum(a["confirmed_count"] for a in grp),
            "pending_ks": sum(a["pending_ks"] for a in grp),
            "pending_count": sum(a["pending_count"] for a in grp),
        }
    return summary


_THEME_EMERALD = {
    "banner_bg": {"red": 0.114, "green": 0.369, "blue": 0.286},
    "subhdr_bg": {"red": 0.867, "green": 0.957, "blue": 0.910},
    "kpi_bg": {"red": 0.937, "green": 0.984, "blue": 0.957},
    "tblhdr_bg": {"red": 0.169, "green": 0.420, "blue": 0.345},
    "zebra_bg": {"red": 0.969, "green": 0.988, "blue": 0.980},
    "tab_color": {"red": 0.220, "green": 0.718, "blue": 0.510},
}

_THEME_TEAL = {
    "banner_bg": {"red": 0.114, "green": 0.345, "blue": 0.478},
    "subhdr_bg": {"red": 0.863, "green": 0.941, "blue": 0.980},
    "kpi_bg": {"red": 0.941, "green": 0.973, "blue": 0.996},
    "tblhdr_bg": {"red": 0.169, "green": 0.427, "blue": 0.569},
    "zebra_bg": {"red": 0.965, "green": 0.984, "blue": 0.996},
    "tab_color": {"red": 0.294, "green": 0.702, "blue": 0.902},
}

_THEME_NAVY = {
    "banner_bg": {"red": 0.204, "green": 0.275, "blue": 0.478},
    "subhdr_bg": {"red": 0.910, "green": 0.925, "blue": 0.988},
    "kpi_bg": {"red": 0.957, "green": 0.965, "blue": 0.996},
    "tblhdr_bg": {"red": 0.267, "green": 0.345, "blue": 0.569},
    "zebra_bg": {"red": 0.973, "green": 0.976, "blue": 0.996},
    "tab_color": {"red": 0.490, "green": 0.557, "blue": 0.902},
}

_THEME_ROSE = {
    "banner_bg": {"red": 0.451, "green": 0.184, "blue": 0.302},
    "subhdr_bg": {"red": 0.988, "green": 0.906, "blue": 0.953},
    "kpi_bg": {"red": 1.0, "green": 0.957, "blue": 0.976},
    "tblhdr_bg": {"red": 0.561, "green": 0.247, "blue": 0.384},
    "zebra_bg": {"red": 1.0, "green": 0.973, "blue": 0.984},
    "tab_color": {"red": 0.933, "green": 0.455, "blue": 0.635},
}

_THEME_GOLD_EXEC = {
    "banner_bg": {"red": 0.141, "green": 0.329, "blue": 0.263},
    "subhdr_bg": {"red": 0.996, "green": 0.949, "blue": 0.780},
    "kpi_bg": {"red": 1.0, "green": 0.984, "blue": 0.922},
    "tblhdr_bg": {"red": 0.204, "green": 0.412, "blue": 0.345},
    "zebra_bg": {"red": 1.0, "green": 0.988, "blue": 0.949},
    "tab_color": {"red": 0.957, "green": 0.722, "blue": 0.227},
}


def _pill_badge_style(raw_val: str) -> tuple[dict, dict] | None:
    """Return cute pastel (bg_rgb, fg_rgb) badge pairs for roles, chat categories, and statuses."""
    v = (raw_val or "").strip().lower()
    if not v:
        return None
    if v in ("confirmed", "active", "true", "finance") or v.startswith("auto"):
        return (
            {"red": 0.820, "green": 0.980, "blue": 0.898},
            {"red": 0.024, "green": 0.373, "blue": 0.275},
        )
    if v in ("pending", "super admin") or "homework" in v:
        return (
            {"red": 0.996, "green": 0.949, "blue": 0.780},
            {"red": 0.573, "green": 0.251, "blue": 0.055},
        )
    if v in ("admin", "primary", "middle", "high") or v.startswith("student"):
        return (
            {"red": 0.859, "green": 0.918, "blue": 0.996},
            {"red": 0.118, "green": 0.251, "blue": 0.686},
        )
    if v in ("schoolwide", "teachers", "dismissed"):
        return (
            {"red": 0.929, "green": 0.914, "blue": 0.996},
            {"red": 0.357, "green": 0.129, "blue": 0.714},
        )
    if v in ("rejected", "removed", "auto-removed", "kicked", "left", "false", "inactive"):
        return (
            {"red": 1.0, "green": 0.894, "blue": 0.902},
            {"red": 0.620, "green": 0.071, "blue": 0.224},
        )
    return None


def _get_sheet_metadata_cached(
    ss: gspread.Spreadsheet, sheet_id: int | None = None
) -> dict:
    """Fetch spreadsheet metadata with a short TTL, invalidating automatically if charts on `sheet_id` were mutated."""
    global _sheet_meta_cache
    now = time.time()
    ss_key = id(ss)
    if (
        sheet_id not in _dirty_chart_sids
        and _sheet_meta_cache is not None
        and _sheet_meta_cache[0] == ss_key
        and (now - _sheet_meta_cache[1]) < _META_TTL
    ):
        return _sheet_meta_cache[2]
    meta = ss.fetch_sheet_metadata()
    _sheet_meta_cache = (ss_key, now, meta)
    _dirty_chart_sids.clear()
    return meta


def _existing_chart_delete_requests(
    ss: gspread.Spreadsheet, sheet_id: int
) -> list[dict]:
    """Build deleteEmbeddedObject requests for all existing charts on `sheet_id`."""
    try:
        meta = _get_sheet_metadata_cached(ss, sheet_id=sheet_id)
        reqs = []
        for s in meta.get("sheets", []):
            props = s.get("properties", {})
            if props.get("sheetId") == sheet_id:
                for ch in s.get("charts", []):
                    cid = ch.get("chartId")
                    if cid is not None:
                        reqs.append({"deleteEmbeddedObject": {"objectId": cid}})
        return reqs
    except Exception:
        return []


def _pie_chart_req(
    sheet_id: int,
    title: str,
    domain_row_start: int,
    domain_row_end: int,
    domain_col: int,
    series_col: int,
    anchor_row: int,
    anchor_col: int,
    width: int = 385,
    height: int = 222,
) -> dict:
    return {
        "addChart": {
            "chart": {
                "spec": {
                    "title": title,
                    "titleTextFormat": {
                        "bold": True,
                        "fontSize": 11,
                        "fontFamily": "Nunito",
                    },
                    "backgroundColor": {"red": 0.99, "green": 0.995, "blue": 0.995},
                    "pieChart": {
                        "legendPosition": "RIGHT_LEGEND",
                        "pieHole": 0.45,
                        "domain": {
                            "sourceRange": {
                                "sources": [
                                    {
                                        "sheetId": sheet_id,
                                        "startRowIndex": domain_row_start,
                                        "endRowIndex": domain_row_end,
                                        "startColumnIndex": domain_col,
                                        "endColumnIndex": domain_col + 1,
                                    }
                                ]
                            }
                        },
                        "series": {
                            "sourceRange": {
                                "sources": [
                                    {
                                        "sheetId": sheet_id,
                                        "startRowIndex": domain_row_start,
                                        "endRowIndex": domain_row_end,
                                        "startColumnIndex": series_col,
                                        "endColumnIndex": series_col + 1,
                                    }
                                ]
                            }
                        },
                    },
                },
                "position": {
                    "overlayPosition": {
                        "anchorCell": {
                            "sheetId": sheet_id,
                            "rowIndex": anchor_row,
                            "columnIndex": anchor_col,
                        },
                        "offsetXPixels": 8,
                        "offsetYPixels": 4,
                        "widthPixels": width,
                        "heightPixels": height,
                    }
                },
            }
        }
    }


def _basic_chart_req(
    sheet_id: int,
    title: str,
    chart_type: str,
    row_start: int,
    row_end: int,
    domain_col: int,
    series_specs: list[tuple[int, dict]],
    anchor_row: int,
    anchor_col: int,
    width: int = 460,
    height: int = 240,
    header_count: int = 0,
    stacked_type: str = "NOT_STACKED",
) -> dict:
    # In Google Sheets API: BAR plots series along BOTTOM_AXIS; COLUMN plots series along LEFT_AXIS.
    is_bar = chart_type.upper() == "BAR"
    domain_axis_pos = "LEFT_AXIS" if is_bar else "BOTTOM_AXIS"
    series_axis_pos = "BOTTOM_AXIS" if is_bar else "LEFT_AXIS"
    return {
        "addChart": {
            "chart": {
                "spec": {
                    "title": title,
                    "titleTextFormat": {
                        "bold": True,
                        "fontSize": 11,
                        "fontFamily": "Nunito",
                    },
                    "backgroundColor": {"red": 0.99, "green": 0.995, "blue": 0.995},
                    "basicChart": {
                        "chartType": chart_type.upper(),
                        "legendPosition": "BOTTOM_LEGEND"
                        if len(series_specs) > 1
                        else "NO_LEGEND",
                        "headerCount": header_count,
                        "stackedType": stacked_type,
                        "axis": [
                            {"position": domain_axis_pos},
                            {"position": series_axis_pos},
                        ],
                        "domains": [
                            {
                                "domain": {
                                    "sourceRange": {
                                        "sources": [
                                            {
                                                "sheetId": sheet_id,
                                                "startRowIndex": row_start,
                                                "endRowIndex": row_end,
                                                "startColumnIndex": domain_col,
                                                "endColumnIndex": domain_col + 1,
                                            }
                                        ]
                                    }
                                }
                            }
                        ],
                        "series": [
                            {
                                "series": {
                                    "sourceRange": {
                                        "sources": [
                                            {
                                                "sheetId": sheet_id,
                                                "startRowIndex": row_start,
                                                "endRowIndex": row_end,
                                                "startColumnIndex": s_col,
                                                "endColumnIndex": s_col + 1,
                                            }
                                        ]
                                    }
                                },
                                "targetAxis": series_axis_pos,
                                "colorStyle": {"rgbColor": rgb},
                            }
                            for s_col, rgb in series_specs
                        ],
                    },
                },
                "position": {
                    "overlayPosition": {
                        "anchorCell": {
                            "sheetId": sheet_id,
                            "rowIndex": anchor_row,
                            "columnIndex": anchor_col,
                        },
                        "offsetXPixels": 8,
                        "offsetYPixels": 4,
                        "widthPixels": width,
                        "heightPixels": height,
                    }
                },
            }
        }
    }


def _apply_sheet_theme(
    ss: gspread.Spreadsheet,
    ws: gspread.Worksheet,
    header_row_num: int,
    summary_count: int,
    num_cols: int,
    data_rows: list[list[str]],
    theme: dict = _THEME_EMERALD,
    status_col_idx: int | None = None,
    method_col_idx: int | None = None,
    badge_col_idx: int | None = None,
    currency_cols: tuple[int, ...] = (),
    plain_text_cols: tuple[int, ...] = (),
    chart_builders: list | None = None,
):
    """Apply adorable pastel boutique styling: hidden gridlines, Nunito font, airy padding, card borders, badges, and charts."""
    sheet_id = getattr(ws, "id", None)
    if sheet_id is None or not hasattr(ss, "batch_update"):
        return

    banner_cols = max(num_cols, 5)
    summary_end_row = 2 + summary_count  # 1-based inclusive
    border_soft = {
        "style": "SOLID",
        "color": {"red": 0.88, "green": 0.91, "blue": 0.90},
    }
    border_card = {"style": "SOLID_MEDIUM", "color": theme["banner_bg"]}
    table_end_row = header_row_num + max(len(data_rows), 1)
    spacer_row_idx = header_row_num - 2  # 0-based index of blank spacer row
    cell_pad = {"top": 4, "bottom": 4, "left": 10, "right": 10}
    zebra_bg = theme.get("zebra_bg", {"red": 0.969, "green": 0.988, "blue": 0.980})

    try:
        requests = _existing_chart_delete_requests(ss, sheet_id)
        requests.extend(
            [
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": sheet_id,
                            "tabColor": theme["tab_color"],
                            "gridProperties": {
                                "frozenRowCount": header_row_num,
                                "hideGridlines": True,
                            },
                        },
                        "fields": "tabColor,gridProperties.frozenRowCount,gridProperties.hideGridlines",
                    }
                },
                # Global cozy rounded typography + generous cell padding
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": table_end_row + 10,
                            "startColumnIndex": 0,
                            "endColumnIndex": max(banner_cols, 12),
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "textFormat": {"fontFamily": "Nunito", "fontSize": 10},
                                "padding": cell_pad,
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(textFormat(fontFamily,fontSize),padding,verticalAlignment)",
                    }
                },
                # Spacious boutique row heights (fit side charts neatly)
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 0,
                            "endIndex": 1,
                        },
                        "properties": {"pixelSize": 46},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 1,
                            "endIndex": 2,
                        },
                        "properties": {"pixelSize": 31},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 2,
                            "endIndex": max(summary_end_row, 3),
                        },
                        "properties": {"pixelSize": 27},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": max(spacer_row_idx, 2),
                            "endIndex": header_row_num - 1,
                        },
                        "properties": {"pixelSize": 16},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": header_row_num - 1,
                            "endIndex": header_row_num,
                        },
                        "properties": {"pixelSize": 35},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": header_row_num,
                            "endIndex": table_end_row,
                        },
                        "properties": {"pixelSize": 30},
                        "fields": "pixelSize",
                    }
                },
                # Row 1: Hero Title Banner
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": banner_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["banner_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 13,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # Row 2: Summary Sub-Header
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 2,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["subhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 10,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 0.08,
                                        "green": 0.16,
                                        "blue": 0.13,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # KPI Card Borders
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": summary_end_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                # Table Header Row
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": header_row_num - 1,
                            "endRowIndex": header_row_num,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["tblhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 10,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                                "horizontalAlignment": "LEFT",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,horizontalAlignment)",
                    }
                },
                # Table Data Grid Card Borders
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": header_row_num - 1,
                            "endRowIndex": table_end_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
            ]
        )

        if summary_count >= 1:
            # KPI Zebra + Highlight primary KPI Row 3
            for k_idx in range(2, summary_end_row):
                bg = (
                    theme["kpi_bg"]
                    if k_idx == 2
                    else (
                        {"red": 0.975, "green": 0.988, "blue": 0.982}
                        if k_idx % 2 == 0
                        else {"red": 1, "green": 1, "blue": 1}
                    )
                )
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": k_idx,
                                "endRowIndex": k_idx + 1,
                                "startColumnIndex": 0,
                                "endColumnIndex": 5,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": bg,
                                    "textFormat": {
                                        "bold": (k_idx == 2),
                                        "fontFamily": "Nunito",
                                    },
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                        }
                    }
                )
            # Number format for summary values & counts (cols B & D)
            for sc in (1, 3):
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": 2,
                                "endRowIndex": summary_end_row,
                                "startColumnIndex": sc,
                                "endColumnIndex": sc + 1,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "numberFormat": {
                                        "type": "NUMBER",
                                        "pattern": "#,##0",
                                    },
                                    "horizontalAlignment": "RIGHT",
                                }
                            },
                            "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                        }
                    }
                )

        # Currency formatting on data columns
        for c_idx in currency_cols:
            if c_idx < num_cols:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": header_row_num,
                                "endRowIndex": table_end_row,
                                "startColumnIndex": c_idx,
                                "endColumnIndex": c_idx + 1,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "numberFormat": {
                                        "type": "NUMBER",
                                        "pattern": "#,##0",
                                    },
                                    "horizontalAlignment": "RIGHT",
                                }
                            },
                            "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                        }
                    }
                )

        # Plain-text format (e.g. phone numbers with leading 0)
        for p_idx in plain_text_cols:
            if p_idx < num_cols:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": header_row_num,
                                "endRowIndex": table_end_row + 50,
                                "startColumnIndex": p_idx,
                                "endColumnIndex": p_idx + 1,
                            },
                            "cell": {
                                "userEnteredFormat": {"numberFormat": {"type": "TEXT"}}
                            },
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    }
                )

        # Zebra rows + Method, Role/Category & Status pill badges
        for offset, row_vals in enumerate(data_rows):
            r_idx = header_row_num + offset
            bg = zebra_bg if offset % 2 == 1 else {"red": 1.0, "green": 1.0, "blue": 1.0}
            requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": r_idx,
                            "endRowIndex": r_idx + 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": bg,
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,verticalAlignment)",
                    }
                }
            )
            if badge_col_idx is not None and badge_col_idx < num_cols:
                b_raw = str(row_vals[badge_col_idx] if badge_col_idx < len(row_vals) else "")
                b_style = _pill_badge_style(b_raw)
                if b_style:
                    requests.append(
                        {
                            "repeatCell": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "startRowIndex": r_idx,
                                    "endRowIndex": r_idx + 1,
                                    "startColumnIndex": badge_col_idx,
                                    "endColumnIndex": badge_col_idx + 1,
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "backgroundColor": b_style[0],
                                        "textFormat": {
                                            "bold": True,
                                            "foregroundColor": b_style[1],
                                        },
                                        "horizontalAlignment": "CENTER",
                                    }
                                },
                                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                            }
                        }
                    )
            if method_col_idx is not None and method_col_idx < num_cols:
                m_val = (
                    str(
                        row_vals[method_col_idx]
                        if method_col_idx < len(row_vals)
                        else ""
                    )
                    .strip()
                    .upper()
                )
                m_badge = _method_pill_style(m_val)
                if m_badge:
                    requests.append(
                        {
                            "repeatCell": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "startRowIndex": r_idx,
                                    "endRowIndex": r_idx + 1,
                                    "startColumnIndex": method_col_idx,
                                    "endColumnIndex": method_col_idx + 1,
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "backgroundColor": m_badge[0],
                                        "textFormat": {
                                            "bold": True,
                                            "foregroundColor": m_badge[1],
                                        },
                                        "horizontalAlignment": "CENTER",
                                    }
                                },
                                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                            }
                        }
                    )
            if status_col_idx is not None and status_col_idx < num_cols:
                st_val = str(
                    row_vals[status_col_idx] if status_col_idx < len(row_vals) else ""
                )
                badge_style = _pill_badge_style(st_val)
                if badge_style:
                    requests.append(
                        {
                            "repeatCell": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "startRowIndex": r_idx,
                                    "endRowIndex": r_idx + 1,
                                    "startColumnIndex": status_col_idx,
                                    "endColumnIndex": status_col_idx + 1,
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "backgroundColor": badge_style[0],
                                        "textFormat": {
                                            "bold": True,
                                            "foregroundColor": badge_style[1],
                                        },
                                        "horizontalAlignment": "CENTER",
                                    }
                                },
                                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                            }
                        }
                    )

        # Auto-resize visible columns cleanly
        requests.append(
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": max(num_cols, 5),
                    }
                }
            }
        )
        if chart_builders:
            for fn in chart_builders:
                requests.append(fn(sheet_id))

        ss.batch_update({"requests": requests})
        _dirty_chart_sids.add(sheet_id)
    except Exception as e:
        print(f"[sheets] _apply_sheet_theme({ws.title}) skipped: {e}")


def _write_decorated_tab(
    ss: gspread.Spreadsheet,
    tab_title: str,
    banner_title: str,
    summary_rows: list[list[str]],
    headers: list[str],
    data_rows: list[list[str]],
    theme: dict = _THEME_EMERALD,
    status_col_idx: int | None = None,
    method_col_idx: int | None = None,
    badge_col_idx: int | None = None,
    currency_cols: tuple[int, ...] = (),
    plain_text_cols: tuple[int, ...] = (),
    chart_builders: list | None = None,
    min_rows: int = 200,
) -> tuple[bool, gspread.Worksheet]:
    """Rewrite a worksheet cleanly using unified Banner + KPI Summary + Styled Header + Data layout + Charts."""
    now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
    num_cols = max(len(headers), 5)
    grid: list[list[str]] = (
        [
            [banner_title, "Time Zone: MMT (UTC+6:30)", "", "Last Synced", now_str],
            [
                "Summary Category",
                "Value / Total",
                "Unit",
                "Count / Details",
                "Description",
            ],
        ]
        + summary_rows
        + [
            [""],
            list(headers),
        ]
        + data_rows
    )

    header_row_num = (
        2 + len(summary_rows) + 2
    )  # row1 + row2 + summaries + spacer + headerRow
    created = False
    ss_key = (id(ss), tab_title)
    cached_ws = _worksheet_cache.get(ss_key)
    if cached_ws and (time.time() - cached_ws[0]) < _WORKSHEET_TTL:
        ws = cached_ws[1]
    else:
        try:
            ws = ss.worksheet(tab_title)
        except gspread.WorksheetNotFound:
            ws = ss.add_worksheet(
                title=tab_title, rows=max(min_rows, len(grid) + 50), cols=max(num_cols, 16)
            )
            created = True
        _worksheet_cache[ss_key] = (time.time(), ws)

    if getattr(ws, "col_count", num_cols) < max(
        num_cols, 16 if chart_builders else num_cols
    ):
        ws.add_cols(max(num_cols, 16 if chart_builders else num_cols) - ws.col_count)

    # Set plain-text number format first on phone columns so leading 0s survive USER_ENTERED
    sheet_id = getattr(ws, "id", None)
    if sheet_id is not None and hasattr(ss, "batch_update") and plain_text_cols:
        try:
            pre_reqs = [
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": header_row_num,
                            "endRowIndex": header_row_num + max(len(data_rows), 20),
                            "startColumnIndex": p_idx,
                            "endColumnIndex": p_idx + 1,
                        },
                        "cell": {
                            "userEnteredFormat": {"numberFormat": {"type": "TEXT"}}
                        },
                        "fields": "userEnteredFormat.numberFormat",
                    }
                }
                for p_idx in plain_text_cols
                if p_idx < num_cols
            ]
            if pre_reqs:
                ss.batch_update({"requests": pre_reqs})
        except Exception:
            pass

    if hasattr(ws, "clear"):
        ws.clear()

    end_col = _col_letter(num_cols)
    ws.update(
        values=grid,
        range_name=f"A1:{end_col}{len(grid)}",
        value_input_option="USER_ENTERED",
    )
    if _batch_rows_cache is not None:
        _batch_rows_cache[tab_title] = [list(r) for r in grid]
    _apply_sheet_theme(
        ss=ss,
        ws=ws,
        header_row_num=header_row_num,
        summary_count=len(summary_rows),
        num_cols=len(headers),
        data_rows=data_rows,
        theme=theme,
        status_col_idx=status_col_idx,
        method_col_idx=method_col_idx,
        badge_col_idx=badge_col_idx,
        currency_cols=currency_cols,
        plain_text_cols=plain_text_cols,
        chart_builders=chart_builders,
    )
    return created, ws


def _donation_chart_builders(title_prefix: str) -> list:
    return [
        lambda sid: _pie_chart_req(
            sheet_id=sid,
            title=f"{title_prefix} — Payment Method Share",
            domain_row_start=3,
            domain_row_end=6,
            domain_col=0,
            series_col=1,
            anchor_row=0,
            anchor_col=6,
            width=385,
            height=222,
        ),
        lambda sid: _basic_chart_req(
            sheet_id=sid,
            title=f"{title_prefix} — Method & Pending (Ks)",
            chart_type="BAR",
            row_start=3,
            row_end=7,
            domain_col=0,
            series_specs=[(1, {"red": 0.14, "green": 0.52, "blue": 0.36})],
            anchor_row=0,
            anchor_col=11,
            width=410,
            height=222,
            header_count=0,
        ),
    ]


def _donation_summary_rows(start_row: int = 11) -> list[list[str]]:
    return [
        [
            "💰 Total Confirmed Donations",
            f'=SUMIFS(P{start_row}:P, O{start_row}:O, "Confirmed")',
            "Ks",
            f'=COUNTIF(O{start_row}:O, "Confirmed")',
            "Admin-confirmed donations total",
        ],
        [
            "🟦 KBZPay Total (Confirmed)",
            f'=SUMIFS(P{start_row}:P, D{start_row}:D, "KBZ*", O{start_row}:O, "Confirmed")',
            "Ks",
            f'=COUNTIFS(D{start_row}:D, "KBZ*", O{start_row}:O, "Confirmed")',
            "KBZPay confirmed total",
        ],
        [
            "🟨 WavePay Total (Confirmed)",
            f'=SUMIFS(P{start_row}:P, D{start_row}:D, "Wave*", O{start_row}:O, "Confirmed")',
            "Ks",
            f'=COUNTIFS(D{start_row}:D, "Wave*", O{start_row}:O, "Confirmed")',
            "WavePay confirmed total",
        ],
        [
            "🔷 NUGPay Total (Confirmed)",
            f'=SUMIFS(P{start_row}:P, D{start_row}:D, "NUG*", O{start_row}:O, "Confirmed")',
            "Ks",
            f'=COUNTIFS(D{start_row}:D, "NUG*", O{start_row}:O, "Confirmed")',
            "NUGPay confirmed total",
        ],
        [
            "⏳ Pending Verification",
            f'=SUMIFS(E{start_row}:E, O{start_row}:O, "Pending")',
            "Ks",
            f'=COUNTIF(O{start_row}:O, "Pending")',
            "Awaiting admin approval",
        ],
        [
            "❌ Rejected",
            f'=SUMIFS(E{start_row}:E, O{start_row}:O, "Rejected")',
            "Ks",
            f'=COUNTIF(O{start_row}:O, "Rejected")',
            "Rejected submissions",
        ],
    ]


def _format_month_worksheet_with_accounts(
    ss: gspread.Spreadsheet,
    ws: gspread.Worksheet,
    tab_title: str,
    tx_header_row: int,
    tx_rows: list[list[str]],
    row_styles: dict,
):
    """Apply rich dashboard styling, isolated provider subtotals, audit table & 3 native charts on a Monthly Sheet."""
    sheet_id = getattr(ws, "id", None)
    if sheet_id is None or not hasattr(ss, "batch_update"):
        return

    theme = _THEME_EMERALD
    num_cols = len(_DONATIONS_HEADERS)
    subtotal_rows: list[int] = row_styles.get("subtotal_rows", [])
    audit_banner_row: int = row_styles["audit_banner_row"]
    audit_first_row: int = row_styles["audit_first_row"]
    audit_last_row: int = row_styles["audit_last_row"]
    grand_total_row: int = row_styles["grand_total_row"]
    account_rows: list[tuple[int, str]] = row_styles.get("account_rows", [])
    audit_rows_meta: list[tuple[int, str]] = row_styles.get("audit_rows_meta", [])

    tx_banner_row = tx_header_row - 1
    tx_end_row = tx_header_row + max(len(tx_rows), 1)
    border_soft = {
        "style": "SOLID",
        "color": {"red": 0.88, "green": 0.91, "blue": 0.90},
    }
    border_card = {"style": "SOLID_MEDIUM", "color": theme["banner_bg"]}
    total_block_rows = max(1, grand_total_row - 11)
    used_acct_height = 28 + 28 + (total_block_rows * 30)
    n_audit = max(1, audit_last_row - audit_first_row + 1)
    chart3_h = max(210, min(260, 120 + n_audit * 34))
    spacer_px = max(18, chart3_h + 14 - used_acct_height)

    try:
        requests = _existing_chart_delete_requests(ss, sheet_id)
        requests.extend(
            [
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": sheet_id,
                            "tabColor": theme["tab_color"],
                            "gridProperties": {
                                "hideGridlines": True,
                                "frozenRowCount": 1,
                            },
                        },
                        "fields": "tabColor,gridProperties.hideGridlines,gridProperties.frozenRowCount",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": tx_end_row + 10,
                            "startColumnIndex": 0,
                            "endColumnIndex": max(num_cols, 12),
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "textFormat": {"fontFamily": "Nunito", "fontSize": 10},
                                "padding": {"top": 4, "bottom": 4, "left": 10, "right": 10},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(textFormat(fontFamily,fontSize),padding,verticalAlignment)",
                    }
                },
                # Heights: Banner 46, Subhdr 31, 6 KPIs 27, Spacer 16
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 0,
                            "endIndex": 1,
                        },
                        "properties": {"pixelSize": 40},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 1,
                            "endIndex": 2,
                        },
                        "properties": {"pixelSize": 28},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 2,
                            "endIndex": 8,
                        },
                        "properties": {"pixelSize": 25},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 8,
                            "endIndex": 9,
                        },
                        "properties": {"pixelSize": 14},
                        "fields": "pixelSize",
                    }
                },
                # Per-account + Audit section heights (30px height for crisp brand logos)
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 9,
                            "endIndex": 11,
                        },
                        "properties": {"pixelSize": 28},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 11,
                            "endIndex": grand_total_row,
                        },
                        "properties": {"pixelSize": 30},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": grand_total_row,
                            "endIndex": grand_total_row + 1,
                        },
                        "properties": {"pixelSize": spacer_px},
                        "fields": "pixelSize",
                    }
                },
                # Transactions section heights
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": tx_banner_row - 1,
                            "endIndex": tx_header_row,
                        },
                        "properties": {"pixelSize": 34},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": tx_header_row,
                            "endIndex": tx_end_row,
                        },
                        "properties": {"pixelSize": 30},
                        "fields": "pixelSize",
                    }
                },
                # Top Hero Banner & KPI Card
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["banner_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 13,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 2,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["subhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 0.08,
                                        "green": 0.16,
                                        "blue": 0.13,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 3,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["kpi_bg"],
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat)",
                    }
                },
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 8,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 8,
                            "startColumnIndex": 1,
                            "endColumnIndex": 2,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 8,
                            "startColumnIndex": 3,
                            "endColumnIndex": 4,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                # Per-Account Section Banner (Row 10), Header (Row 11), Audit Banner & Grand Total Row
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 9,
                            "endRowIndex": 10,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.90,
                                    "green": 0.95,
                                    "blue": 0.92,
                                },
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 11,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": theme["banner_bg"],
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 10,
                            "endRowIndex": 11,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["tblhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": audit_banner_row - 1,
                            "endRowIndex": audit_banner_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.90,
                                    "green": 0.95,
                                    "blue": 0.92,
                                },
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 10,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": theme["banner_bg"],
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": grand_total_row - 1,
                            "endRowIndex": grand_total_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["subhdr_bg"],
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 10,
                            "endRowIndex": grand_total_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 11,
                            "endRowIndex": grand_total_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 1,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "horizontalAlignment": "CENTER",
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 11,
                            "endRowIndex": grand_total_row,
                            "startColumnIndex": 3,
                            "endColumnIndex": 4,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "TEXT"},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 11,
                            "endRowIndex": grand_total_row,
                            "startColumnIndex": 4,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment,verticalAlignment)",
                    }
                },
                # Individual Donations Section Banner + Header + Borders
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_banner_row - 1,
                            "endRowIndex": tx_banner_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.90,
                                    "green": 0.95,
                                    "blue": 0.92,
                                },
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 11,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": theme["banner_bg"],
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_header_row - 1,
                            "endRowIndex": tx_header_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["tblhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_header_row - 1,
                            "endRowIndex": tx_end_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                # Transactions currency & plain-text phone cols
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_header_row,
                            "endRowIndex": tx_end_row,
                            "startColumnIndex": 4,
                            "endColumnIndex": 6,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_header_row,
                            "endRowIndex": tx_end_row,
                            "startColumnIndex": 15,
                            "endColumnIndex": 16,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": tx_header_row,
                            "endRowIndex": tx_end_row + 50,
                            "startColumnIndex": 7,
                            "endColumnIndex": 10,
                        },
                        "cell": {
                            "userEnteredFormat": {"numberFormat": {"type": "TEXT"}}
                        },
                        "fields": "userEnteredFormat.numberFormat",
                    }
                },
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": num_cols,
                        }
                    }
                },
            ]
        )

        # Brand tiles (Col A) & method pills (Col B) on individual account rows & provider subtotals
        for r_idx, mk in account_rows:
            tile = _method_tile_style(mk.upper())
            if tile:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx - 1,
                                "endRowIndex": r_idx,
                                "startColumnIndex": 0,
                                "endColumnIndex": 1,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": tile[0],
                                    "textFormat": {
                                        "bold": True,
                                        "fontSize": 9,
                                        "foregroundColor": tile[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                        }
                    }
                )
            p_style = _method_pill_style(mk.upper())
            if p_style:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx - 1,
                                "endRowIndex": r_idx,
                                "startColumnIndex": 1,
                                "endColumnIndex": 2,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": p_style[0],
                                    "textFormat": {
                                        "bold": True,
                                        "foregroundColor": p_style[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                        }
                    }
                )
        for r_idx in subtotal_rows:
            requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": r_idx - 1,
                            "endRowIndex": r_idx,
                            "startColumnIndex": 0,
                            "endColumnIndex": 7,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {"red": 0.94, "green": 0.97, "blue": 0.99},
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                }
            )
        for r_idx, mk in audit_rows_meta:
            tile = _method_tile_style(mk.upper())
            if tile:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx - 1,
                                "endRowIndex": r_idx,
                                "startColumnIndex": 0,
                                "endColumnIndex": 1,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": tile[0],
                                    "textFormat": {
                                        "bold": True,
                                        "fontSize": 9,
                                        "foregroundColor": tile[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                        }
                    }
                )
            p_style = _method_pill_style(mk.upper())
            if p_style:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx - 1,
                                "endRowIndex": r_idx,
                                "startColumnIndex": 1,
                                "endColumnIndex": 2,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": p_style[0],
                                    "textFormat": {
                                        "bold": True,
                                        "foregroundColor": p_style[1],
                                    },
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                        }
                    }
                )

        # Method & Status pill badges on individual transaction rows
        for offset, row_vals in enumerate(tx_rows):
            r_idx = tx_header_row + offset
            bg = (
                {"red": 0.968, "green": 0.984, "blue": 0.996}
                if offset % 2 == 1
                else {"red": 1.0, "green": 1.0, "blue": 1.0}
            )
            requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": r_idx,
                            "endRowIndex": r_idx + 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": bg,
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,verticalAlignment)",
                    }
                }
            )
            m_val = str(row_vals[3] if len(row_vals) > 3 else "").strip().upper()
            m_badge = _method_pill_style(m_val)
            if m_badge:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx,
                                "endRowIndex": r_idx + 1,
                                "startColumnIndex": 3,
                                "endColumnIndex": 4,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": m_badge[0],
                                    "textFormat": {
                                        "bold": True,
                                        "foregroundColor": m_badge[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                        }
                    }
                )
            st_val = str(row_vals[14] if len(row_vals) > 14 else "").strip().lower()
            st_badge = None
            if st_val == "confirmed":
                st_badge = (
                    {"red": 0.82, "green": 0.98, "blue": 0.90},
                    {"red": 0.02, "green": 0.37, "blue": 0.27},
                )
            elif st_val == "pending":
                st_badge = (
                    {"red": 0.99, "green": 0.95, "blue": 0.78},
                    {"red": 0.57, "green": 0.25, "blue": 0.05},
                )
            elif st_val == "rejected":
                st_badge = (
                    {"red": 0.99, "green": 0.89, "blue": 0.89},
                    {"red": 0.60, "green": 0.11, "blue": 0.11},
                )
            if st_badge:
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx,
                                "endRowIndex": r_idx + 1,
                                "startColumnIndex": 14,
                                "endColumnIndex": 15,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": st_badge[0],
                                    "textFormat": {
                                        "bold": True,
                                        "foregroundColor": st_badge[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                        }
                    }
                )

        # Charts 1 & 2 (Top Summary Zone) + Chart 3 (Audit Provider Totals at I10)
        for builder in _donation_chart_builders(tab_title):
            requests.append(builder(sheet_id))
        if audit_last_row >= audit_first_row:
            requests.append(
                _basic_chart_req(
                    sheet_id=sheet_id,
                    title=f"{tab_title} — Audit Totals by Provider (All Accounts Sum)",
                    chart_type="BAR",
                    row_start=audit_first_row - 1,
                    row_end=audit_last_row,
                    domain_col=1,
                    series_specs=[
                        (4, {"red": 0.14, "green": 0.52, "blue": 0.36}),
                        (6, {"red": 0.92, "green": 0.58, "blue": 0.08}),
                    ],
                    anchor_row=9,
                    anchor_col=8,
                    width=450,
                    height=chart3_h,
                    header_count=0,
                )
            )
        ss.batch_update({"requests": requests})
        _dirty_chart_sids.add(sheet_id)
    except Exception as e:
        print(
            f"[sheets] _format_month_worksheet_with_accounts({tab_title}) skipped: {e}"
        )


def sync_month_sheet(year: int | None = None, month: int | None = None) -> dict:
    """
    Create/update the monthly worksheet (e.g. '2026 December') with:
      - Monthly Total, KBZPay Total, WavePay Total, NUGPay Total (live formulas)
      - Receiving Account Breakdown table (each KBZPay / WavePay / NUGPay account + Ks total & pending)
      - 3 native Google Sheets charts (Method Donut, Method/Pending Bar, Per-Account Bar)
      - All donation rows belonging to that year/month
    """
    now = _mmt_now()
    y = year if year is not None else now.year
    m = month if month is not None else now.month
    tab_title = month_tab_name(y, m)
    prefix = f"{y:04d}-{m:02d}"

    try:
        ss = _get_spreadsheet()
        ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
        _ensure_donations_n_header(ws_don)
        hdr_row, headers, all_rows = _read_table(
            ws_don, "Submitted At", _DONATIONS_HEADERS
        )

        by_method_num, by_class_method, _ = _build_accounts_lookup()
        month_records: list[dict] = []
        month_data_rows: list[list[str]] = []
        for idx, raw_row in enumerate(all_rows[hdr_row:], start=hdr_row + 1):
            if not any(str(c).strip() for c in raw_row):
                continue
            rec = _row_to_donation_dict(headers, raw_row, row_num=idx)
            ym = _parse_donation_year_month(rec.get("Submitted At", ""))
            if ym != (y, m):
                continue
            # Ensure resolved/normalized receiving account in monthly table so SUMIFS matches per-account cleanly
            _, _, canonical_to = _resolve_donation_recipient(
                rec, by_method_num, by_class_method
            )
            row_copy = [str(rec.get(h, "")) for h in _DONATIONS_HEADERS]
            if canonical_to and canonical_to != "Unspecified":
                row_copy[8] = canonical_to
                rec["To Account"] = canonical_to
            month_records.append(rec)
            month_data_rows.append(row_copy)

        summary = _compute_monthly_summary_from_records(
            month_records, include_empty_configured=True
        )
        acct_items = summary["by_account"]

        # Build isolated provider sections: KBZPay accounts -> KBZPay Subtotal,
        # WavePay accounts -> WavePay Subtotal, NUGPay accounts -> NUGPay Subtotal,
        # followed by Final Audit Reconciliation (All KBZ + All Wave + All NUG -> Final Grand Total).
        sections_order: list[tuple[str, list[dict]]] = []
        for mk in ("KBZ", "Wave", "NUG"):
            grp = [a for a in acct_items if a.get("method") == mk]
            if not grp:
                grp = [
                    {
                        "method": mk,
                        "account_name": "No active account configured",
                        "account_number": "-",
                        "confirmed_ks": 0,
                        "confirmed_count": 0,
                        "pending_ks": 0,
                        "pending_count": 0,
                        "_placeholder": True,
                    }
                ]
            sections_order.append((mk, grp))
        extra_grp = [a for a in acct_items if a.get("method") not in ("KBZ", "Wave", "NUG")]
        if extra_grp:
            sections_order.append(("Other", extra_grp))

        total_block_rows = (
            sum(len(grp) + 1 for _, grp in sections_order)
            + 1  # audit banner
            + len(sections_order)
            + 1  # final grand total row
        )
        tx_header_row = 11 + total_block_rows + 3  # +spacer +tx_banner +tx_header
        tx_start = tx_header_row + 1

        acct_section_rows: list[list[str]] = []
        account_rows_meta: list[tuple[int, str]] = []
        subtotal_rows_meta: list[tuple[int, str, int]] = []
        cur_r = 12

        for mk, grp in sections_order:
            start_r = cur_r
            logo_f = _method_brand_mark(mk)
            disp_mk = _method_display_name(mk)
            for a in grp:
                crit_m = f'D{tx_start}:D, "{mk}*", ' if mk != "Other" else ""
                acct_section_rows.append(
                    [
                        logo_f,
                        disp_mk,
                        a.get("account_name", "") or "-",
                        a.get("account_number", "-"),
                        f'=SUMIFS(P{tx_start}:P, {crit_m}I{tx_start}:I, D{cur_r}, O{tx_start}:O, "Confirmed")',
                        f'=COUNTIFS({crit_m}I{tx_start}:I, D{cur_r}, O{tx_start}:O, "Confirmed")',
                        f'=SUMIFS(E{tx_start}:E, {crit_m}I{tx_start}:I, D{cur_r}, O{tx_start}:O, "Pending")',
                    ]
                )
                account_rows_meta.append((cur_r, mk))
                cur_r += 1
            end_r = cur_r - 1
            real_cnt = sum(1 for a in grp if not a.get("_placeholder"))
            acct_section_rows.append(
                [
                    logo_f,
                    f"{_method_badge_prefix(mk)} {disp_mk} Subtotal",
                    f"{real_cnt} account(s)",
                    f"ALL {disp_mk}",
                    f"=SUM(E{start_r}:E{end_r})",
                    f"=SUM(F{start_r}:F{end_r})",
                    f"=SUM(G{start_r}:G{end_r})",
                ]
            )
            subtotal_rows_meta.append((cur_r, mk, real_cnt))
            cur_r += 1

        audit_banner_row = cur_r
        acct_section_rows.append(
            [
                f"🧾 FINAL AUDIT RECONCILIATION — Provider Totals & Grand Total ({tab_title})",
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )
        cur_r += 1

        audit_first_row = cur_r
        audit_rows_meta: list[tuple[int, str]] = []
        for sub_r, mk, real_cnt in subtotal_rows_meta:
            disp_mk = _method_display_name(mk)
            acct_section_rows.append(
                [
                    _method_brand_mark(mk),
                    f"{_method_badge_prefix(mk)} All {disp_mk} Accounts Sum",
                    f"{real_cnt} account(s)",
                    f"{disp_mk} Total",
                    f"=E{sub_r}",
                    f"=F{sub_r}",
                    f"=G{sub_r}",
                ]
            )
            audit_rows_meta.append((cur_r, mk))
            cur_r += 1
        audit_last_row = cur_r - 1

        grand_total_row = cur_r
        acct_section_rows.append(
            [
                "✅ TOTAL",
                "💰 FINAL GRAND TOTAL (All KBZ + Wave + NUG)",
                "",
                "AUDIT TOTAL",
                f"=SUM(E{audit_first_row}:E{audit_last_row})",
                f"=SUM(F{audit_first_row}:F{audit_last_row})",
                f"=SUM(G{audit_first_row}:G{audit_last_row})",
            ]
        )

        now_str = now.strftime("%Y-%m-%d %I:%M:%S %p MMT")
        grid: list[list[str]] = (
            [
                [
                    f"🏛️ Monthly Donation Report — {tab_title}",
                    "Time Zone: MMT (UTC+6:30)",
                    "",
                    "Last Synced",
                    now_str,
                ],
                [
                    "Summary Category",
                    "Value / Total",
                    "Unit",
                    "Count / Details",
                    "Description",
                ],
            ]
            + _donation_summary_rows(tx_start)
            + [
                [""],
                [
                    f"🏦 Receiving Account Breakdown — Isolated by Provider ({tab_title})"
                ],
                [
                    "Brand",
                    "Payment Method",
                    "Account Holder Name",
                    "Account Number / ID",
                    "Confirmed Total (Ks)",
                    "Confirmed Count",
                    "Pending (Ks)",
                ],
            ]
            + acct_section_rows
            + [
                [""],
                [f"📋 Individual Donation Transactions — {tab_title}"],
                list(_DONATIONS_HEADERS),
            ]
            + month_data_rows
        )

        created = False
        ss_key_m = (id(ss), tab_title)
        cached_m = _worksheet_cache.get(ss_key_m)
        if cached_m and (time.time() - cached_m[0]) < _WORKSHEET_TTL:
            ws_m = cached_m[1]
        else:
            try:
                ws_m = ss.worksheet(tab_title)
            except gspread.WorksheetNotFound:
                ws_m = ss.add_worksheet(
                    title=tab_title,
                    rows=max(200, len(grid) + 50),
                    cols=len(_DONATIONS_HEADERS),
                )
                created = True
            _worksheet_cache[ss_key_m] = (time.time(), ws_m)

        if getattr(ws_m, "col_count", len(_DONATIONS_HEADERS)) < len(
            _DONATIONS_HEADERS
        ):
            ws_m.add_cols(len(_DONATIONS_HEADERS) - ws_m.col_count)

        # Pre-set TEXT format on Account ID col D (12..grand_total) and tx From/To/TX cols H:J before USER_ENTERED
        sheet_id = getattr(ws_m, "id", None)
        if sheet_id is not None and hasattr(ss, "batch_update"):
            try:
                ss.batch_update(
                    {
                        "requests": [
                            {
                                "repeatCell": {
                                    "range": {
                                        "sheetId": sheet_id,
                                        "startRowIndex": 11,
                                        "endRowIndex": grand_total_row,
                                        "startColumnIndex": 3,
                                        "endColumnIndex": 4,
                                    },
                                    "cell": {
                                        "userEnteredFormat": {
                                            "numberFormat": {"type": "TEXT"}
                                        }
                                    },
                                    "fields": "userEnteredFormat.numberFormat",
                                }
                            },
                            {
                                "repeatCell": {
                                    "range": {
                                        "sheetId": sheet_id,
                                        "startRowIndex": tx_header_row,
                                        "endRowIndex": tx_header_row
                                        + max(len(month_data_rows), 20),
                                        "startColumnIndex": 7,
                                        "endColumnIndex": 10,
                                    },
                                    "cell": {
                                        "userEnteredFormat": {
                                            "numberFormat": {"type": "TEXT"}
                                        }
                                    },
                                    "fields": "userEnteredFormat.numberFormat",
                                }
                            },
                        ]
                    }
                )
            except Exception:
                pass

        if hasattr(ws_m, "clear"):
            ws_m.clear()

        end_col = _col_letter(len(_DONATIONS_HEADERS))
        ws_m.update(
            values=grid,
            range_name=f"A1:{end_col}{len(grid)}",
            value_input_option="USER_ENTERED",
        )
        _format_month_worksheet_with_accounts(
            ss=ss,
            ws=ws_m,
            tab_title=tab_title,
            tx_header_row=tx_header_row,
            tx_rows=month_data_rows,
            row_styles={
                "account_rows": account_rows_meta,
                "subtotal_rows": [r for r, _, _ in subtotal_rows_meta],
                "audit_banner_row": audit_banner_row,
                "audit_first_row": audit_first_row,
                "audit_last_row": audit_last_row,
                "audit_rows_meta": audit_rows_meta,
                "grand_total_row": grand_total_row,
            },
        )
        _ensured_month_tabs.add(tab_title)

        summary.update(
            {
                "tab_title": tab_title,
                "month": prefix,
                "created": created,
                "row_count": len(month_data_rows),
            }
        )
        return summary
    except Exception as e:
        print(f"[sheets] sync_month_sheet({tab_title}) failed: {e}")
        return {"tab_title": tab_title, "month": prefix, "error": str(e)}


def _decorate_all_sheets_body(ss: gspread.Spreadsheet) -> dict:
    """Core single-pass decorate & sync worker over all tabs."""
    global _donations_header_checked
    decorated: list[str] = []

    # 1. Master Donations (Start to End, 18 cols, same KPI layout as monthly tabs)
    ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
    _ensure_donations_n_header(ws_don)
    d_hdr_row, d_headers, d_rows = _read_table(
        ws_don, "Submitted At", _DONATIONS_HEADERS
    )
    don_data = []
    for idx, r in enumerate(d_rows[d_hdr_row:], start=d_hdr_row + 1):
        if not any(str(c).strip() for c in r):
            continue
        rec = _row_to_donation_dict(d_headers, r, row_num=idx)
        don_data.append([str(rec.get(h, "")) for h in _DONATIONS_HEADERS])
    _write_decorated_tab(
        ss,
        _DONATIONS_SHEET,
        "🏛️ All-Time Donation Ledger — Donations (Start to End)",
        _donation_summary_rows(11),
        _DONATIONS_HEADERS,
        don_data,
        theme=_THEME_EMERALD,
        status_col_idx=14,
        method_col_idx=3,
        currency_cols=(4, 5, 15),
        plain_text_cols=(7, 8, 9),
        chart_builders=_donation_chart_builders("All-Time"),
        min_rows=1000,
    )
    _donations_header_checked = True
    decorated.append(_DONATIONS_SHEET)

    # 2. All Monthly Tabs ("YYYY Month")
    synced_months = sync_all_monthly_sheets()
    for res in synced_months:
        if "tab_title" in res:
            decorated.append(res["tab_title"])

    # 2b. Annual Sheets (auto after Dec 30 every year, or sync already-created Annual tabs)
    synced_annuals = sync_due_annual_sheets()
    for res in synced_annuals:
        if "tab_title" in res:
            decorated.append(res["tab_title"])

    # 3. Admins Tab (header row 7, data row 8+)
    ws_adm = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
    adm_recs = _table_records(ws_adm, "Admin User ID", _ADMINS_HEADERS)
    adm_data = [[str(r.get(h, "")) for h in _ADMINS_HEADERS] for r in adm_recs]
    _write_decorated_tab(
        ss,
        _ADMINS_SHEET,
        "👨‍💼 Authorized Administrators Directory — Admins",
        [
            [
                "👨‍💼 Active Admins",
                '=COUNTIF(E8:E, "active")',
                "Admins",
                "100%",
                "Authorized to verify & broadcast",
            ],
            [
                "⭐ Super Admins",
                '=COUNTIF(D8:D, "Super Admin")',
                "Admins",
                "",
                "ENV ADMIN_IDS",
            ],
            [
                "📋 Total Listed Rows",
                "=COUNTA(A8:A)",
                "Rows",
                "",
                "Total entries in directory",
            ],
        ],
        _ADMINS_HEADERS,
        adm_data,
        theme=_THEME_NAVY,
        status_col_idx=4,
        badge_col_idx=3,
        plain_text_cols=(0,),
    )
    decorated.append(_ADMINS_SHEET)

    # 4. Payment Accounts Tab (header row 8, data row 9+)
    ws_acc = _ensure_tab(_ACCOUNTS_SHEET, _ACCOUNTS_HEADERS)
    acc_recs = _table_records(ws_acc, "Class", _ACCOUNTS_HEADERS)
    acc_data = []
    for r in acc_recs:
        row_vals = [str(r.get(h, "")) for h in _ACCOUNTS_HEADERS]
        # Preserve leading 0 on phone numbers for display
        row_vals[2] = _normalize_myanmar_phone_display(row_vals[2])
        row_vals[4] = _normalize_myanmar_phone_display(row_vals[4])
        acc_data.append(row_vals)
    _write_decorated_tab(
        ss,
        _ACCOUNTS_SHEET,
        "💳 Class Payment Accounts Directory — Payment Accounts",
        [
            [
                "🏫 Active Classes Shown to Students",
                "=COUNTIF(H9:H, TRUE)",
                "Classes",
                "=COUNTA(A9:A)",
                "Classes listed in Student flow",
            ],
            [
                "🟦 KBZPay Configured",
                "=COUNTA(C9:C)",
                "Accounts",
                "",
                "Classes accepting KBZPay",
            ],
            [
                "🟨 WavePay Configured",
                "=COUNTA(E9:E)",
                "Accounts",
                "",
                "Classes accepting WavePay",
            ],
            [
                "🔷 NUGPay Configured",
                "=COUNTA(G9:G)",
                "Accounts",
                "",
                "Classes accepting NUGPay",
            ],
        ],
        _ACCOUNTS_HEADERS,
        acc_data,
        theme=_THEME_NAVY,
        status_col_idx=7,
        plain_text_cols=(2, 4, 6),
        chart_builders=[
            lambda sid: _basic_chart_req(
                sheet_id=sid,
                title="Payment Methods Coverage by Class",
                chart_type="COLUMN",
                row_start=3,
                row_end=6,
                domain_col=0,
                series_specs=[(1, {"red": 0.20, "green": 0.35, "blue": 0.60})],
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=190,
                header_count=0,
            )
        ],
    )
    decorated.append(_ACCOUNTS_SHEET)

    # 5. Users Tab (header row 6, data row 7+)
    ws_usr = _ensure_tab(_USERS_SHEET, _USERS_HEADERS)
    usr_recs = _table_records(ws_usr, "User ID", _USERS_HEADERS)
    usr_data = [[str(r.get(h, "")) for h in _USERS_HEADERS] for r in usr_recs]
    _write_decorated_tab(
        ss,
        _USERS_SHEET,
        "👥 Registered Bot Users & Sessions — Users",
        [
            [
                "👥 Total Registered Users",
                "=COUNTA(A7:A)",
                "Users",
                "",
                "Available for DM broadcast",
            ],
            [
                "🔄 Active Donation Sessions",
                "=COUNTA(D7:D)",
                "Sessions",
                "",
                "Live step state backup",
            ],
        ],
        _USERS_HEADERS,
        usr_data,
        theme=_THEME_TEAL,
        plain_text_cols=(0,),
    )
    decorated.append(_USERS_SHEET)

    # 6. Monitored Chats Tab (header row 8, data row 9+)
    ws_ch = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
    ch_recs = _table_records(ws_ch, "Chat ID", _CHATS_HEADERS)
    ch_data = [[str(r.get(h, "")) for h in _CHATS_HEADERS] for r in ch_recs]
    _write_decorated_tab(
        ss,
        _CHATS_SHEET,
        "🛡️ Protected K-12 Groups & Channels — Monitored Chats",
        [
            [
                "🛡️ Active Protected Chats",
                '=COUNTIF(D9:D, "active")',
                "Chats",
                "=COUNTA(A9:A)",
                "K-12 protection enabled",
            ],
            [
                "📚 Grade Level (Primary/Middle/High)",
                '=COUNTIF(F9:F, "Primary")+COUNTIF(F9:F, "Middle")+COUNTIF(F9:F, "High")',
                "Chats",
                "",
                "Grade-targeted groups/channels",
            ],
            [
                "🏫 Schoolwide Chats",
                '=COUNTIF(F9:F, "Schoolwide")',
                "Chats",
                "",
                "Schoolwide announcements",
            ],
            [
                "👩‍🏫 Teachers Chats",
                '=COUNTIF(F9:F, "Teachers")',
                "Chats",
                "",
                "Teacher groups/channels",
            ],
        ],
        _CHATS_HEADERS,
        ch_data,
        theme=_THEME_NAVY,
        status_col_idx=3,
        badge_col_idx=5,
        plain_text_cols=(0,),
        chart_builders=[
            lambda sid: _pie_chart_req(
                sheet_id=sid,
                title="Protected Chats by Category",
                domain_row_start=3,
                domain_row_end=6,
                domain_col=0,
                series_col=1,
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=190,
            )
        ],
    )
    decorated.append(_CHATS_SHEET)

    # 7. Moderation Settings Tab (header row 6, data row 7+)
    ws_ms = _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
    ms_recs = _table_records(ws_ms, "Chat ID", _MOD_SETTINGS_HEADERS)
    ms_data = [[str(r.get(h, "")) for h in _MOD_SETTINGS_HEADERS] for r in ms_recs]
    _write_decorated_tab(
        ss,
        _MOD_SETTINGS_SHEET,
        "⚙️ K-12 Safety Policy Overrides — Moderation Settings",
        [
            [
                "⚙️ Configured Rule Rows",
                "=COUNTA(A7:A)",
                "Rules",
                "",
                "GLOBAL or per-chat policies",
            ],
            [
                "📄 Homework Mode Enabled",
                "=COUNTIF(I7:I, TRUE)",
                "Active",
                "",
                "Allows clean homework PDFs & photos",
            ],
        ],
        _MOD_SETTINGS_HEADERS,
        ms_data,
        theme=_THEME_NAVY,
    )
    decorated.append(_MOD_SETTINGS_SHEET)

    # 8. Moderation Logs Tab (header row 8, data row 9+)
    ws_ml = _ensure_tab(_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS)
    ml_recs = _table_records(ws_ml, "Timestamp", _MOD_LOGS_HEADERS)
    ml_data = [[str(r.get(h, "")) for h in _MOD_LOGS_HEADERS] for r in ml_recs]
    _write_decorated_tab(
        ss,
        _MOD_LOGS_SHEET,
        "📜 K-12 Security Audit Trail — Moderation Logs",
        [
            [
                "📜 Total Logged Violations",
                "=COUNTA(A9:A)",
                "Events",
                "",
                "All blocked/muted incidents",
            ],
            [
                "🔗 Non-Admin Links Blocked",
                '=COUNTIF(F9:F, "link")',
                "Events",
                "",
                "Unauthorized URLs removed",
            ],
            [
                "🤬 Harassment / Slurs Blocked",
                '=COUNTIF(F9:F, "harassment")',
                "Events",
                "",
                "EN + MM toxic messages removed",
            ],
            [
                "🔞 NSFW Media Blocked",
                '=COUNTIF(F9:F, "nsfw_media")',
                "Events",
                "",
                "Explicit media removed",
            ],
        ],
        _MOD_LOGS_HEADERS,
        ml_data,
        theme=_THEME_ROSE,
        plain_text_cols=(1, 3),
        chart_builders=[
            lambda sid: _basic_chart_req(
                sheet_id=sid,
                title="Safety Interventions by Category",
                chart_type="BAR",
                row_start=3,
                row_end=6,
                domain_col=0,
                series_specs=[(1, {"red": 0.78, "green": 0.22, "blue": 0.22})],
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=190,
                header_count=0,
            )
        ],
    )
    decorated.append(_MOD_LOGS_SHEET)

    # 9. Settings Tab (header row 6, data row 7+)
    ws_set = _ensure_tab(_SETTINGS_SHEET, _SETTINGS_HEADERS)
    set_recs = _table_records(ws_set, "Key", _SETTINGS_HEADERS)
    set_data = [[str(r.get(h, "")) for h in _SETTINGS_HEADERS] for r in set_recs]
    _write_decorated_tab(
        ss,
        _SETTINGS_SHEET,
        "🔧 Bot Messages & Custom Keywords — Settings",
        [
            [
                "🔧 Total Setting Keys",
                "=COUNTA(A7:A)",
                "Keys",
                "",
                "Runtime bot configuration",
            ],
            [
                "🚫 Banned Keywords Status",
                '=IF(COUNTIF(A7:A, "mod_banned_words")>0, "Configured", "Default")',
                "Status",
                "",
                "Custom moderation keywords",
            ],
        ],
        _SETTINGS_HEADERS,
        set_data,
        theme=_THEME_TEAL,
    )
    decorated.append(_SETTINGS_SHEET)

    # 9b. Admin Logs Tab (header row 8, data row 9+)
    ws_al = _ensure_tab(_ADMIN_LOGS_SHEET, _ADMIN_LOGS_HEADERS)
    al_recs = _table_records(ws_al, "Timestamp", _ADMIN_LOGS_HEADERS)
    al_data = [[str(r.get(h, "")) for h in _ADMIN_LOGS_HEADERS] for r in al_recs]
    _write_decorated_tab(
        ss,
        _ADMIN_LOGS_SHEET,
        "🗂️ Administrator Audit Trail — Admin Logs",
        [
            [
                "🗂️ Total Admin Actions",
                "=COUNTA(A9:A)",
                "Actions",
                "",
                "All logged administrator operations",
            ],
            [
                "✅ Donations Verified / Rejected",
                '=COUNTIF(D9:D, "*DONATION*")',
                "Actions",
                "",
                "Approve / Edit+Approve / Reject",
            ],
            [
                "📢 Broadcasts Sent",
                '=COUNTIF(D9:D, "BROADCAST")',
                "Broadcasts",
                "",
                "Schoolwide / Category / DM broadcasts",
            ],
            [
                "🛡️ Groups & System Actions",
                '=COUNTIF(D9:D, "*CHAT*")+COUNTIF(D9:D, "*SYNC*")+COUNTIF(D9:D, "*UNMUTE*")',
                "Actions",
                "",
                "Chats, Sheets Sync, Unmute & Annual",
            ],
        ],
        _ADMIN_LOGS_HEADERS,
        al_data,
        theme=_THEME_NAVY,
        plain_text_cols=(1,),
        chart_builders=[
            lambda sid: _basic_chart_req(
                sheet_id=sid,
                title="Admin Audit Activity Overview",
                chart_type="BAR",
                row_start=3,
                row_end=6,
                domain_col=0,
                series_specs=[(1, {"red": 0.16, "green": 0.28, "blue": 0.48})],
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=195,
                header_count=0,
            )
        ],
    )
    decorated.append(_ADMIN_LOGS_SHEET)

    # 9c. Safety Reports Tab (header row 8, data row 9+)
    ws_sr = _ensure_tab(_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS)
    sr_recs = _table_records(ws_sr, "Report ID", _SAFETY_REPORTS_HEADERS)
    sr_data = [[str(r.get(h, "")) for h in _SAFETY_REPORTS_HEADERS] for r in sr_recs]
    _write_decorated_tab(
        ss,
        _SAFETY_REPORTS_SHEET,
        "🚨 Media & Homework Safety Reports Queue — Safety Reports",
        [
            [
                "⏳ Pending Admin Review",
                '=COUNTIF(M9:M, "Pending")',
                "Reports",
                "",
                "Awaiting admin approval to remove",
            ],
            [
                "🗑️ Removed by Admin / Auto",
                '=COUNTIF(M9:M, "Removed")+COUNTIF(M9:M, "Auto-Removed")',
                "Removed",
                "",
                "Inappropriate media deleted",
            ],
            [
                "✅ Safe / Dismissed",
                '=COUNTIF(M9:M, "Dismissed")',
                "Dismissed",
                "",
                "Cleared safe homework media",
            ],
            [
                "📚 Homework Reports",
                '=COUNTIF(E9:E, "Homework")',
                "Reports",
                "",
                "0-cost auto check in Homework groups",
            ],
        ],
        _SAFETY_REPORTS_HEADERS,
        sr_data,
        theme=_THEME_ROSE,
        status_col_idx=12,
        badge_col_idx=4,
        plain_text_cols=(0, 2, 5, 7, 9, 10),
        chart_builders=[
            lambda sid: _basic_chart_req(
                sheet_id=sid,
                title="Safety Reports Status",
                chart_type="BAR",
                row_start=3,
                row_end=6,
                domain_col=0,
                series_specs=[(1, {"red": 0.78, "green": 0.22, "blue": 0.22})],
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=190,
                header_count=0,
            )
        ],
    )
    decorated.append(_SAFETY_REPORTS_SHEET)

    # 9d. Receipt Hashes Tab (header row 6, data row 7+)
    ws_rh = _ensure_tab(_RECEIPT_HASHES_SHEET, _RECEIPT_HASHES_HEADERS)
    rh_recs = _table_records(ws_rh, "Timestamp", _RECEIPT_HASHES_HEADERS)
    rh_data = [[str(r.get(h, "")) for h in _RECEIPT_HASHES_HEADERS] for r in rh_recs]
    _write_decorated_tab(
        ss,
        _RECEIPT_HASHES_SHEET,
        "🔎 Anti-Edit Perceptual Hashes — Receipt Hashes",
        [
            [
                "🔎 Tracked Receipt Fingerprints",
                "=COUNTA(A7:A)",
                "Hashes",
                "",
                "64-bit dHash + center-crop hashes",
            ],
            [
                "⚠️ Anti-Edit Warnings",
                '=COUNTIFS(F7:F, "<>", F7:F, "<>None")',
                "Warnings",
                "",
                "Flagged editor metadata / mismatch",
            ],
        ],
        _RECEIPT_HASHES_HEADERS,
        rh_data,
        theme=_THEME_ROSE,
        plain_text_cols=(2, 3, 4, 6),
    )
    decorated.append(_RECEIPT_HASHES_SHEET)

    # 9e. Students Directory & Progress Tab (header row 8, data row 9+)
    stu_data = _compute_students_rows_from_ss(ss)
    _write_decorated_tab(
        ss,
        _STUDENTS_SHEET,
        "🎓 Student Profiles & Contribution Summary — Students",
        [
            [
                "🎓 Unique Student IDs",
                "=COUNTA(A9:A)",
                "Students",
                "",
                "Registered / donating Student IDs",
            ],
            [
                "✅ Students With Confirmed Donations",
                '=COUNTIF(F9:F, ">0")',
                "Students",
                "",
                "Verified by Finance/Admin",
            ],
            [
                "💰 Total Confirmed Student Support (Ks)",
                "=SUM(H9:H)",
                "Ks",
                "",
                "Sum across all student accounts",
            ],
            [
                "🏅 Total Certificates Earned",
                "=SUM(I9:I)",
                "Certificates",
                "",
                "Official QR-verified certificates issued",
            ],
        ],
        _STUDENTS_HEADERS,
        stu_data,
        theme=_THEME_TEAL,
        plain_text_cols=(0, 2, 10),
        currency_cols=(7,),
        chart_builders=[
            lambda sid: _basic_chart_req(
                sheet_id=sid,
                title="Student Participation Overview",
                chart_type="BAR",
                row_start=3,
                row_end=5,
                domain_col=0,
                series_specs=[(1, {"red": 0.08, "green": 0.45, "blue": 0.42})],
                anchor_row=0,
                anchor_col=6,
                width=380,
                height=190,
                header_count=0,
            )
        ],
    )
    decorated.append(_STUDENTS_SHEET)

    # 9f. Certificate Records Tab (header row 8, data row 9+)
    ws_cert = _ensure_tab(_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS)
    cert_recs = _table_records(ws_cert, "Certificate ID", _CERTIFICATES_HEADERS)
    cert_data = [[str(r.get(h, "")) for h in _CERTIFICATES_HEADERS] for r in cert_recs]
    _write_decorated_tab(
        ss,
        _CERTIFICATES_SHEET,
        "🏅 Official Issued Certificates Ledger — Certificate Records",
        [
            [
                "🏅 Total Certificates Issued",
                "=COUNTA(A9:A)",
                "Certificates",
                "",
                "All QR-verified certificates logged",
            ],
            [
                "🤖 Auto-Issued (Admin Approved)",
                '=COUNTIF(I9:I, "Auto*")',
                "Issued",
                "",
                "Sent upon Finance/Admin confirmation",
            ],
            [
                "🎓 Student Downloads / Custom Name",
                '=COUNTIF(I9:I, "Student*")',
                "Downloaded",
                "",
                "Re-issued via /certificate button",
            ],
            [
                "💰 Certified Amount Sum (Ks)",
                "=SUM(F9:F)",
                "Ks",
                "",
                "Total certified contribution value",
            ],
        ],
        _CERTIFICATES_HEADERS,
        cert_data,
        theme=_THEME_GOLD_EXEC,
        badge_col_idx=8,
        plain_text_cols=(0, 2, 6, 7, 10),
        currency_cols=(5,),
    )
    decorated.append(_CERTIFICATES_SHEET)

    return {
        "decorated": decorated,
        "synced_months": synced_months,
        "synced_annuals": synced_annuals,
    }


def _sync_and_decorate_internal(
    ss: gspread.Spreadsheet | None = None,
    skip_preload: bool = False,
) -> dict:
    """Prefetch worksheets and tab values in batch so setup/sync consumes ~5 reads instead of ~55."""
    global _batch_rows_cache
    ss = ss or _get_spreadsheet()
    own_batch = _batch_rows_cache is None
    if not skip_preload:
        _preload_worksheets(ss)
    if own_batch:
        _prefetch_batch_rows(
            ss,
            [
                _DONATIONS_SHEET,
                _ADMINS_SHEET,
                _ACCOUNTS_SHEET,
                _SETTINGS_SHEET,
                _USERS_SHEET,
                _CHATS_SHEET,
                _MOD_SETTINGS_SHEET,
                _MOD_LOGS_SHEET,
                _ADMIN_LOGS_SHEET,
                _SAFETY_REPORTS_SHEET,
                _RECEIPT_HASHES_SHEET,
                _STUDENTS_SHEET,
                _CERTIFICATES_SHEET,
            ],
        )
    try:
        return _decorate_all_sheets_body(ss)
    finally:
        if own_batch:
            _batch_rows_cache = None


def decorate_all_sheets() -> list[str]:
    """
    Upgrade and decorate EVERY sheet tab (Donations, Admins, Monthly tabs, Payment Accounts,
    Users, Monitored Chats, Moderation Settings, Moderation Logs, Settings, Admin Logs).
    """
    return _sync_and_decorate_internal()["decorated"]


def sync_and_decorate_all() -> dict:
    """Single-pass decorate + monthly sync + annual sync with minimal Google Sheets API reads."""
    return _sync_and_decorate_internal()


# ─── Annual Sheet & Yearly Rollover After December 30 ("2026 Annual") ─────────

_MONTH_NAMES_LONG = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def annual_tab_name(year: int | None = None) -> str:
    """Format canonical annual report sheet title such as '2026 Annual'."""
    now = _mmt_now()
    y = year if year is not None else now.year
    return f"{y} Annual"


def is_annual_sheet_due(year: int, now_mmt: datetime | None = None) -> bool:
    """
    Annual sheet automation triggers after December 30 every year (i.e. Dec 31 onward MMT),
    or for any past completed year (< current_mmt.year).
    """
    now = now_mmt or _mmt_now()
    if year < now.year:
        return True
    if year == now.year and now.month == 12 and now.day >= 31:
        return True
    return False


def _format_annual_worksheet(
    ss: gspread.Spreadsheet,
    ws: gspread.Worksheet,
    year: int,
    class_count: int,
):
    """Apply executive annual dashboard styling & 3 native embedded Google Sheets charts."""
    sheet_id = getattr(ws, "id", None)
    if sheet_id is None or not hasattr(ss, "batch_update"):
        return

    theme = _THEME_GOLD_EXEC
    border_soft = {
        "style": "SOLID",
        "color": {"red": 0.82, "green": 0.87, "blue": 0.85},
    }
    border_card = {"style": "SOLID_MEDIUM", "color": theme["banner_bg"]}
    class_end_row = 28 + max(class_count, 1)  # header row 28 (1-based) + data rows

    try:
        requests = _existing_chart_delete_requests(ss, sheet_id)
        requests.extend(
            [
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": sheet_id,
                            "tabColor": theme["tab_color"],
                            "gridProperties": {
                                "hideGridlines": True,
                                "frozenRowCount": 1,
                            },
                        },
                        "fields": "tabColor,gridProperties.hideGridlines,gridProperties.frozenRowCount",
                    }
                },
                # Global typography
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": class_end_row + 15,
                            "startColumnIndex": 0,
                            "endColumnIndex": 18,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "textFormat": {"fontFamily": "Nunito", "fontSize": 10},
                                "padding": {"top": 4, "bottom": 4, "left": 10, "right": 10},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(textFormat(fontFamily,fontSize),padding,verticalAlignment)",
                    }
                },
                # Heights
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 0,
                            "endIndex": 1,
                        },
                        "properties": {"pixelSize": 42},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 1,
                            "endIndex": 8,
                        },
                        "properties": {"pixelSize": 28},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 10,
                            "endIndex": 12,
                        },
                        "properties": {"pixelSize": 30},
                        "fields": "pixelSize",
                    }
                },
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 12,
                            "endIndex": 25,
                        },
                        "properties": {"pixelSize": 24},
                        "fields": "pixelSize",
                    }
                },
                # Row 1 Hero Banner
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["banner_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 13,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # KPI Subheader Row 2 & Mini Method Header G2:H2
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 2,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["subhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 0.10,
                                        "green": 0.14,
                                        "blue": 0.10,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 2,
                            "startColumnIndex": 5,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["subhdr_bg"],
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 5,
                            "startColumnIndex": 5,
                            "endColumnIndex": 6,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "horizontalAlignment": "CENTER",
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment)",
                    }
                },
                *[
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sheet_id,
                                "startRowIndex": r_idx,
                                "endRowIndex": r_idx + 1,
                                "startColumnIndex": 5,
                                "endColumnIndex": 6,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": _method_tile_style(mk_u)[0],
                                    "textFormat": {
                                        "bold": True,
                                        "fontSize": 9,
                                        "foregroundColor": _method_tile_style(mk_u)[1],
                                    },
                                    "horizontalAlignment": "CENTER",
                                    "verticalAlignment": "MIDDLE",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                        }
                    }
                    for r_idx, mk_u in ((2, "KBZ"), (3, "WAVE"), (4, "NUG"))
                ],
                # Highlight Hero KPI Row 3
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 3,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["kpi_bg"],
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat)",
                    }
                },
                # KPI & Method Mini-table Borders
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 8,
                            "startColumnIndex": 0,
                            "endColumnIndex": 5,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 5,
                            "startColumnIndex": 5,
                            "endColumnIndex": 8,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                # Section Headers Row 11 & Row 27
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 10,
                            "endRowIndex": 11,
                            "startColumnIndex": 0,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.90,
                                    "green": 0.95,
                                    "blue": 0.92,
                                },
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 11,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": theme["banner_bg"],
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 26,
                            "endRowIndex": 27,
                            "startColumnIndex": 0,
                            "endColumnIndex": 3,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.90,
                                    "green": 0.95,
                                    "blue": 0.92,
                                },
                                "textFormat": {
                                    "bold": True,
                                    "fontSize": 11,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": theme["banner_bg"],
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # Table Headers Row 12 (Months) & Row 28 (Classes)
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 11,
                            "endRowIndex": 12,
                            "startColumnIndex": 0,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["tblhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 27,
                            "endRowIndex": 28,
                            "startColumnIndex": 0,
                            "endColumnIndex": 3,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": theme["tblhdr_bg"],
                                "textFormat": {
                                    "bold": True,
                                    "fontFamily": "Nunito",
                                    "foregroundColor": {
                                        "red": 1,
                                        "green": 1,
                                        "blue": 1,
                                    },
                                },
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # ANNUAL TOTAL Row 25
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 24,
                            "endRowIndex": 25,
                            "startColumnIndex": 0,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {
                                    "red": 0.85,
                                    "green": 0.94,
                                    "blue": 0.89,
                                },
                                "textFormat": {"bold": True, "fontFamily": "Nunito"},
                                "verticalAlignment": "MIDDLE",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                    }
                },
                # Monthly & Class Table Borders
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 11,
                            "endRowIndex": 25,
                            "startColumnIndex": 0,
                            "endColumnIndex": 8,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                {
                    "updateBorders": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 27,
                            "endRowIndex": class_end_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 3,
                        },
                        "top": border_card,
                        "bottom": border_card,
                        "left": border_card,
                        "right": border_card,
                        "innerHorizontal": border_soft,
                        "innerVertical": border_soft,
                    }
                },
                # Number formatting (#,##0 & %)
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 8,
                            "startColumnIndex": 1,
                            "endColumnIndex": 2,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 3,
                            "endRowIndex": 6,
                            "startColumnIndex": 3,
                            "endColumnIndex": 4,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "PERCENT", "pattern": "0.0%"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 2,
                            "endRowIndex": 5,
                            "startColumnIndex": 7,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 12,
                            "endRowIndex": 25,
                            "startColumnIndex": 1,
                            "endColumnIndex": 8,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 28,
                            "endRowIndex": class_end_row,
                            "startColumnIndex": 1,
                            "endColumnIndex": 3,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                                "horizontalAlignment": "RIGHT",
                            }
                        },
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                },
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": 9,
                        }
                    }
                },
                # Chart 1 (Top-Right): Donut Pie of Payment Method Distribution
                _pie_chart_req(
                    sheet_id=sheet_id,
                    title=f"{year} Payment Method Share",
                    domain_row_start=2,
                    domain_row_end=5,
                    domain_col=6,
                    series_col=7,
                    anchor_row=0,
                    anchor_col=9,
                    width=440,
                    height=225,
                ),
                # Chart 2 (Mid-Right): Stacked Column Chart of Jan..Dec Donations by Payment Method
                _basic_chart_req(
                    sheet_id=sheet_id,
                    title=f"{year} Monthly Donations by Payment Method (Ks)",
                    chart_type="COLUMN",
                    row_start=11,
                    row_end=24,
                    domain_col=0,
                    series_specs=[
                        (2, {"red": 0.12, "green": 0.33, "blue": 0.62}),  # KBZPay Deep Blue
                        (3, {"red": 0.92, "green": 0.70, "blue": 0.03}),  # WavePay Gold-Yellow
                        (4, {"red": 0.15, "green": 0.39, "blue": 0.92}),  # NUGPay Royal Blue
                    ],
                    anchor_row=10,
                    anchor_col=9,
                    width=620,
                    height=340,
                    header_count=1,
                    stacked_type="STACKED",
                ),
            ]
        )

        if class_count >= 1:
            requests.append(
                _basic_chart_req(
                    sheet_id=sheet_id,
                    title=f"{year} Donations by Class / Grade (Ks)",
                    chart_type="BAR",
                    row_start=27,
                    row_end=class_end_row,
                    domain_col=0,
                    series_specs=[(1, {"red": 0.06, "green": 0.46, "blue": 0.32})],
                    anchor_row=26,
                    anchor_col=4,
                    width=480,
                    height=max(240, min(420, 90 + class_count * 32)),
                    header_count=1,
                )
            )

        ss.batch_update({"requests": requests})
        _dirty_chart_sids.add(sheet_id)
    except Exception as e:
        print(f"[sheets] _format_annual_worksheet({year}) skipped: {e}")


def sync_annual_sheet(year: int | None = None) -> dict:
    """
    Create/update the Annual Executive Summary Sheet (e.g. '2026 Annual') with:
      - All-Year KPI Summary formulas
      - 12-Month breakdown table (January..December) across KBZPay / WavePay / NUGPay
      - Class/Grade breakdown table
      - 3 Embedded Google Sheets Charts (Method Share Donut, Monthly Stacked Column, Class Bar)
    """
    now = _mmt_now()
    y = year if year is not None else now.year
    tab_title = annual_tab_name(y)

    try:
        ss = _get_spreadsheet()
        ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
        _ensure_donations_n_header(ws_don)
        hdr_row, headers, all_rows = _read_table(
            ws_don, "Submitted At", _DONATIONS_HEADERS
        )

        monthly_buckets = {
            m: {
                "confirmed_ks": 0,
                "kbz": 0,
                "wave": 0,
                "nug": 0,
                "confirmed_cnt": 0,
                "pending_ks": 0,
                "rejected_cnt": 0,
            }
            for m in range(1, 13)
        }
        class_buckets: dict[str, dict[str, int]] = {}

        for idx, raw_row in enumerate(all_rows[hdr_row:], start=hdr_row + 1):
            if not any(str(c).strip() for c in raw_row):
                continue
            rec = _row_to_donation_dict(headers, raw_row, row_num=idx)
            ym = _parse_donation_year_month(rec.get("Submitted At", ""))
            if not ym or ym[0] != y:
                continue
            m_num = ym[1]
            b = monthly_buckets[m_num]
            st = str(rec.get("Status", "Confirmed")).strip().lower()
            ent_amt = int(_clean_int_str(rec.get("Entered Amount (Ks)", "0")))
            if st == "pending":
                b["pending_ks"] += ent_amt
                continue
            if st == "rejected":
                b["rejected_cnt"] += 1
                continue

            conf_amt = int(
                _clean_int_str(
                    rec.get("Confirmed Amount (Ks)")
                    or rec.get("Entered Amount (Ks)")
                    or "0"
                )
            )
            b["confirmed_cnt"] += 1
            b["confirmed_ks"] += conf_amt
            mk = _normalize_method_key(str(rec.get("Payment Method", "")))
            if mk == "KBZ":
                b["kbz"] += conf_amt
            elif mk == "Wave":
                b["wave"] += conf_amt
            elif mk == "NUG":
                b["nug"] += conf_amt

            cls = str(rec.get("Class", "Unknown")).strip() or "Unknown"
            if cls not in class_buckets:
                class_buckets[cls] = {"ks": 0, "cnt": 0}
            class_buckets[cls]["ks"] += conf_amt
            class_buckets[cls]["cnt"] += 1

        now_str = now.strftime("%Y-%m-%d %I:%M:%S %p MMT")
        month_rows = []
        for m_num in range(1, 13):
            b = monthly_buckets[m_num]
            month_rows.append(
                [
                    _MONTH_NAMES_LONG[m_num - 1],
                    str(b["confirmed_ks"]),
                    str(b["kbz"]),
                    str(b["wave"]),
                    str(b["nug"]),
                    str(b["confirmed_cnt"]),
                    str(b["pending_ks"]),
                    str(b["rejected_cnt"]),
                ]
            )

        class_rows = [
            [cls, str(info["ks"]), str(info["cnt"])]
            for cls, info in sorted(
                class_buckets.items(), key=lambda x: (-x[1]["ks"], x[0])
            )
        ]
        if not class_rows:
            class_rows = [["No confirmed classes yet", "0", "0"]]

        grid: list[list[str]] = (
            [
                [
                    f"🏆 {y} Annual Donation & Impact Report",
                    "Time Zone: MMT (UTC+6:30)",
                    "",
                    "Last Synced",
                    now_str,
                ],
                [
                    "Annual Summary Metric",
                    "Total Value",
                    "Unit",
                    "Count / Share",
                    "Description",
                    "Brand",
                    "Payment Method",
                    "Annual Confirmed (Ks)",
                ],
                [
                    "🏆 Annual Confirmed Total",
                    "=B25",
                    "Ks",
                    "=F25",
                    f"All confirmed donations in {y}",
                    _method_brand_mark("KBZ"),
                    "KBZPay",
                    "=C25",
                ],
                [
                    "🟦 KBZPay Annual Total",
                    "=C25",
                    "Ks",
                    "=IF(B3>0, C25/B3, 0)",
                    "Share of annual total",
                    _method_brand_mark("Wave"),
                    "WavePay",
                    "=D25",
                ],
                [
                    "🟨 WavePay Annual Total",
                    "=D25",
                    "Ks",
                    "=IF(B3>0, D25/B3, 0)",
                    "Share of annual total",
                    _method_brand_mark("NUG"),
                    "NUGPay",
                    "=E25",
                ],
                [
                    "🔷 NUGPay Annual Total",
                    "=E25",
                    "Ks",
                    "=IF(B3>0, E25/B3, 0)",
                    "Share of annual total",
                    "",
                    "",
                    "",
                ],
                [
                    "⏳ Pending Verification",
                    "=G25",
                    "Ks",
                    '=COUNTIF(B13:B24, ">0")',
                    "Active giving months",
                    "",
                    "",
                    "",
                ],
                [
                    "❌ Rejected Submissions",
                    "=H25",
                    "Count",
                    "",
                    "Excluded from confirmed totals",
                    "",
                    "",
                    "",
                ],
                [""],
                [""],
                [f"📅 Month-by-Month Breakdown ({y})"],
                [
                    "Month",
                    "Confirmed Total (Ks)",
                    "KBZPay (Ks)",
                    "WavePay (Ks)",
                    "NUGPay (Ks)",
                    "Confirmed Count",
                    "Pending (Ks)",
                    "Rejected Count",
                ],
            ]
            + month_rows
            + [
                [
                    "ANNUAL TOTAL",
                    "=SUM(B13:B24)",
                    "=SUM(C13:C24)",
                    "=SUM(D13:D24)",
                    "=SUM(E13:E24)",
                    "=SUM(F13:F24)",
                    "=SUM(G13:G24)",
                    "=SUM(H13:H24)",
                ],
                [""],
                [f"🎓 Confirmed Contributions by Class / Grade ({y})"],
                ["Class / Grade", "Confirmed Total (Ks)", "Confirmed Count"],
            ]
            + class_rows
        )

        created = False
        try:
            ws_a = ss.worksheet(tab_title)
        except gspread.WorksheetNotFound:
            ws_a = ss.add_worksheet(
                title=tab_title, rows=max(120, len(grid) + 30), cols=18
            )
            created = True

        if getattr(ws_a, "col_count", 18) < 18:
            ws_a.add_cols(18 - ws_a.col_count)
        if hasattr(ws_a, "clear"):
            ws_a.clear()

        ws_a.update(
            values=grid,
            range_name=f"A1:H{len(grid)}",
            value_input_option="USER_ENTERED",
        )
        _format_annual_worksheet(ss, ws_a, y, len(class_buckets))

        return {
            "tab_title": tab_title,
            "year": y,
            "created": created,
            "annual_total_ks": sum(b["confirmed_ks"] for b in monthly_buckets.values()),
            "kbz_total_ks": sum(b["kbz"] for b in monthly_buckets.values()),
            "wave_total_ks": sum(b["wave"] for b in monthly_buckets.values()),
            "nug_total_ks": sum(b["nug"] for b in monthly_buckets.values()),
            "confirmed_count": sum(
                b["confirmed_cnt"] for b in monthly_buckets.values()
            ),
            "pending_ks": sum(b["pending_ks"] for b in monthly_buckets.values()),
            "rejected_count": sum(b["rejected_cnt"] for b in monthly_buckets.values()),
            "by_class": {cls: info["ks"] for cls, info in class_buckets.items()},
        }
    except Exception as e:
        print(f"[sheets] sync_annual_sheet({tab_title}) failed: {e}")
        return {"tab_title": tab_title, "year": y, "error": str(e)}


def sync_due_annual_sheets(force_current_year: bool = False) -> list[dict]:
    """
    Create/update '{year} Annual' sheets when due (after December 30 each year,
    for past years, or if the Annual tab already exists or force_current_year=True).
    """
    now = _mmt_now()
    ss = _get_spreadsheet()
    existing_titles: set[str] = set()
    try:
        existing_titles = set(_preload_worksheets(ss).keys())
    except Exception:
        pass

    candidate_years: set[int] = {now.year}
    try:
        ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
        hdr_row, _, all_rows = _read_table(ws_don, "Submitted At", _DONATIONS_HEADERS)
        for row in all_rows[hdr_row:]:
            if not row:
                continue
            ym = _parse_donation_year_month(row[0])
            if ym:
                candidate_years.add(ym[0])
    except Exception:
        pass

    results: list[dict] = []
    for y in sorted(candidate_years):
        tab_t = annual_tab_name(y)
        due = (
            is_annual_sheet_due(y, now)
            or (tab_t in existing_titles)
            or (force_current_year and y == now.year)
        )
        if due:
            results.append(sync_annual_sheet(y))
    return results


def sync_all_monthly_sheets() -> list[dict]:
    """Ensure the current MMT month tab plus every month in Donations exists and is up to date."""
    months_set: set[tuple[int, int]] = set()
    now = _mmt_now()
    months_set.add((now.year, now.month))
    try:
        ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
        hdr_row, _, all_rows = _read_table(ws_don, "Submitted At", _DONATIONS_HEADERS)
        for row in all_rows[hdr_row:]:
            if not row:
                continue
            ym = _parse_donation_year_month(row[0])
            if ym:
                months_set.add(ym)
    except Exception as e:
        print(f"[sheets] sync_all_monthly_sheets scan failed: {e}")

    results = []
    for y, m in sorted(months_set):
        results.append(sync_month_sheet(y, m))
    return results


def ensure_current_month_sheet() -> str:
    """Fast auto-rollover guard: creates/syncs the current MMT month sheet once per warm instance."""
    tab_title = month_tab_name()
    if tab_title not in _ensured_month_tabs:
        sync_month_sheet()
    return tab_title


# ─── Users & Cross-Container Session Persistence ───────────────────────────────


def register_user(user_id: int, username: str):
    """Add user to Users tab if not already present (supports decorated headers)."""
    try:
        ws = _ensure_tab(_USERS_SHEET, _USERS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "User ID", _USERS_HEADERS)
        uid_str = str(user_id).strip()
        for row in rows[hdr_row:]:
            if row and str(row[0]).strip() == uid_str:
                return
        first_seen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        ws.append_row(
            [uid_str, username, first_seen, ""], value_input_option="USER_ENTERED"
        )
    except Exception as e:
        print(f"[sheets] register_user failed: {e}")


def get_all_user_ids() -> list[int]:
    """Returns all registered user IDs for broadcast."""
    try:
        ws = get_sheet(_USERS_SHEET)
        hdr_row, _, rows = _read_table(ws, "User ID", _USERS_HEADERS)
        return [
            int(str(r[0]).strip())
            for r in rows[hdr_row:]
            if r and str(r[0]).strip().isdigit()
        ]
    except Exception as e:
        print(f"[sheets] get_all_user_ids failed: {e}")
        return []


def save_user_session(user_id: int, step: str, data: dict) -> bool:
    """Persist multi-step flow state into Users col D so Vercel cold starts keep exact progress."""
    if not user_id or user_id <= 0:
        return False
    try:
        ws = get_sheet(_USERS_SHEET)
        hdr_row, hdr, rows = _read_table(ws, "User ID", _USERS_HEADERS)
        if getattr(ws, "col_count", 4) < 4:
            ws.add_cols(4 - ws.col_count)
        if len(hdr) < 4:
            ws.update_cell(hdr_row, 4, "Session State")

        payload = (
            ""
            if (step == "idle" and not data)
            else json.dumps(
                {"step": step, "data": data, "ts": int(time.time())}, ensure_ascii=False
            )
        )
        uid_str = str(user_id).strip()
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip() == uid_str:
                ws.update_cell(idx, 4, payload)
                return True
        if payload:
            first_seen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            ws.append_row(
                [uid_str, uid_str, first_seen, payload],
                value_input_option="USER_ENTERED",
            )
        return True
    except Exception:
        return False


def load_user_session(user_id: int, max_age_seconds: int = 3600) -> dict | None:
    """Load persisted multi-step flow state from Users col D if fresh."""
    if not user_id or user_id <= 0:
        return None
    try:
        ws = get_sheet(_USERS_SHEET)
        hdr_row, _, rows = _read_table(ws, "User ID", _USERS_HEADERS)
        uid_str = str(user_id).strip()
        for row in rows[hdr_row:]:
            if (
                row
                and str(row[0]).strip() == uid_str
                and len(row) > 3
                and str(row[3]).strip()
            ):
                obj = json.loads(str(row[3]).strip())
                if time.time() - int(obj.get("ts", 0)) <= max_age_seconds:
                    return {
                        "step": str(obj.get("step", "idle")),
                        "data": dict(obj.get("data", {})),
                    }
                return None
    except Exception:
        pass
    return None


# ─── Certificate helpers ──────────────────────────────────────────────────────


def get_latest_donation_by_user(
    user_id: int, confirmed_only: bool = False
) -> dict | None:
    """
    Return the most recent Donations row for the given Telegram user_id,
    or None if not found. When confirmed_only=True, only Confirmed rows qualify.
    """
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return None
        target_uid = str(user_id).strip()

        matched_rec = None
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            rec = _row_to_donation_dict(headers, row, row_num=idx)
            if str(rec.get("Telegram User ID", "")).strip() != target_uid:
                continue
            if (
                confirmed_only
                and str(rec.get("Status", "")).strip().lower() != "confirmed"
            ):
                continue
            matched_rec = rec

        return matched_rec
    except Exception as e:
        print(f"[sheets] get_latest_donation_by_user failed: {e}")
        return None


def get_latest_confirmed_donation_by_user(user_id: int) -> dict | None:
    """Return the most recent Admin-Confirmed donation row for certificate issuance."""
    return get_latest_donation_by_user(user_id, confirmed_only=True)


# ─── K-12 Moderation Persistence ──────────────────────────────────────────────


def _ensure_chats_category_header(ws: gspread.Worksheet):
    try:
        hdr_row, hdr, _ = _read_table(ws, "Chat ID", _CHATS_HEADERS)
        if getattr(ws, "col_count", 6) < 6:
            ws.add_cols(6 - ws.col_count)
        if len(hdr) == 5:
            ws.update_cell(hdr_row, 6, "Category")
    except Exception:
        pass


def register_monitored_chat(
    chat_id: int,
    title: str,
    chat_type: str,
    status: str = "active",
    category: str | None = None,
):
    """Register or update a group/channel in the Monitored Chats sheet (cached)."""
    cid = str(chat_id)
    clean_title = (title or f"Chat {cid}").strip()
    cached = _known_chats_cache.get(cid)
    if (
        cached
        and cached[:3] == (clean_title, chat_type, status)
        and (category is None or cached[3] == category)
    ):
        return
    try:
        ws = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
        _ensure_chats_category_header(ws)
        hdr_row, _, rows = _read_table(ws, "Chat ID", _CHATS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == cid:
                existing_cat = row[5].strip() if len(row) > 5 else ""
                final_cat = category if category is not None else existing_cat
                ws.update(
                    values=[[cid, clean_title, chat_type, status, now_str, final_cat]],
                    range_name=f"A{idx}:F{idx}",
                )
                _known_chats_cache[cid] = (clean_title, chat_type, status, final_cat)
                return
        final_cat = category or ""
        ws.append_row(
            [cid, clean_title, chat_type, status, now_str, final_cat],
            value_input_option="USER_ENTERED",
        )
        _known_chats_cache[cid] = (clean_title, chat_type, status, final_cat)
    except Exception as e:
        print(f"[sheets] register_monitored_chat failed: {e}")


def set_chat_category(chat_id: int | str, category: str) -> bool:
    """Assign a broadcast/school category (Primary, Middle, High, Schoolwide, Teachers, Homework) to a chat."""
    cid = str(chat_id)
    cat = category.strip()
    try:
        ws = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
        _ensure_chats_category_header(ws)
        hdr_row, _, rows = _read_table(ws, "Chat ID", _CHATS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        ok = False
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == cid:
                title = row[1] if len(row) > 1 else cid
                ctype = row[2] if len(row) > 2 else "group"
                status = row[3] if len(row) > 3 else "active"
                ws.update(
                    values=[[cid, title, ctype, status, now_str, cat]],
                    range_name=f"A{idx}:F{idx}",
                )
                _known_chats_cache[cid] = (title, ctype, status, cat)
                ok = True
                break
        if not ok:
            ws.append_row(
                [cid, f"Chat {cid}", "group", "active", now_str, cat],
                value_input_option="USER_ENTERED",
            )
            _known_chats_cache[cid] = (f"Chat {cid}", "group", "active", cat)
        if cat.lower() == "homework":
            update_chat_mod_settings(cid, homework_mode=True, media_lock=False, nude_proof=True)
        return True
    except Exception as e:
        print(f"[sheets] set_chat_category failed: {e}")
        return False


def get_chat_category(chat_id: int | str) -> str:
    """Return configured Category for chat_id ('Primary', 'Homework', etc.) or ''."""
    cid = str(chat_id)
    cached = _known_chats_cache.get(cid)
    if cached and len(cached) > 3 and cached[3]:
        return str(cached[3]).strip()
    try:
        for c in get_monitored_chats(active_only=False):
            if str(c.get("Chat ID", "")).strip() == cid:
                cat = str(c.get("Category", "")).strip()
                if cached:
                    _known_chats_cache[cid] = (cached[0], cached[1], cached[2], cat)
                return cat
    except Exception:
        pass
    return ""


def remove_monitored_chat(chat_id: int | str) -> bool:
    """Mark a chat as removed/inactive in Monitored Chats."""
    cid = str(chat_id)
    _known_chats_cache.pop(cid, None)
    try:
        ws = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "Chat ID", _CHATS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == cid:
                ws.update_cell(idx, 4, "removed")
                ws.update_cell(idx, 5, now_str)
                return True
        return False
    except Exception as e:
        print(f"[sheets] remove_monitored_chat failed: {e}")
        return False


def get_monitored_chats(active_only: bool = True) -> list[dict]:
    """Return monitored groups/channels."""
    try:
        ws = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
        records = _table_records(ws, "Chat ID", _CHATS_HEADERS)
        if active_only:
            records = [
                r
                for r in records
                if str(r.get("Status", "active")).strip().lower() == "active"
            ]
        return records
    except Exception as e:
        print(f"[sheets] get_monitored_chats failed: {e}")
        return [
            {
                "Chat ID": cid,
                "Title": item[0],
                "Type": item[1],
                "Status": item[2],
                "Updated At": "",
                "Category": item[3] if len(item) > 3 else "",
            }
            for cid, item in _known_chats_cache.items()
            if (not active_only or item[2] == "active")
        ]


def get_chat_ids_by_category(category: str) -> list[int]:
    """Return active monitored chat IDs matching category ('ALL_CHATS' returns all active chats)."""
    chats = get_monitored_chats(active_only=True)
    result = []
    for c in chats:
        cid_str = str(c.get("Chat ID", "")).strip()
        if not cid_str.lstrip("-").isdigit():
            continue
        if category == "ALL_CHATS":
            result.append(int(cid_str))
        else:
            c_cat = str(c.get("Category", "")).strip()
            if c_cat.lower() == category.strip().lower():
                result.append(int(cid_str))
    return result


def _parse_bool(val, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().upper()
    if s in ("TRUE", "YES", "1", "ON"):
        return True
    if s in ("FALSE", "NO", "0", "OFF"):
        return False
    return default


def _parse_int(val, default: int) -> int:
    try:
        return int(str(val).strip())
    except Exception:
        return default


def get_chat_mod_settings(chat_id: int | str, force_refresh: bool = False) -> dict:
    """
    Load K-12 moderation settings for chat_id, falling back to GLOBAL and defaults.
    Cached for _MOD_SETTINGS_TTL seconds to keep webhook latency low.
    """
    cid = str(chat_id)
    now = time.time()
    if not force_refresh and cid in _mod_settings_cache:
        ts, cached_cfg = _mod_settings_cache[cid]
        if now - ts < _MOD_SETTINGS_TTL:
            return dict(cached_cfg)

    cfg = dict(DEFAULT_MOD_SETTINGS)
    try:
        ws = _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
        records = _table_records(ws, "Chat ID", _MOD_SETTINGS_HEADERS)
        global_row = None
        chat_row = None
        for r in records:
            r_cid = str(r.get("Chat ID", "")).strip()
            if r_cid == "GLOBAL":
                global_row = r
            elif r_cid == cid:
                chat_row = r

        for row in (global_row, chat_row):
            if not row:
                continue
            cfg["links_admin_only"] = _parse_bool(
                row.get("Links Admin Only"), cfg["links_admin_only"]
            )
            cfg["harassment_proof"] = _parse_bool(
                row.get("Harassment Proof"), cfg["harassment_proof"]
            )
            cfg["nude_proof"] = _parse_bool(row.get("Nude Proof"), cfg["nude_proof"])
            cfg["media_lock"] = _parse_bool(row.get("Media Lock"), cfg["media_lock"])
            cfg["auto_mute_strikes"] = _parse_int(
                row.get("Auto Mute Strikes"), cfg["auto_mute_strikes"]
            )
            cfg["warn_in_chat"] = _parse_bool(
                row.get("Warn In Chat"), cfg["warn_in_chat"]
            )
            cfg["homework_mode"] = _parse_bool(
                row.get("Homework Mode"), cfg["homework_mode"]
            )
    except Exception as e:
        print(f"[sheets] get_chat_mod_settings failed: {e}")

    _mod_settings_cache[cid] = (now, dict(cfg))
    return cfg


def update_chat_mod_settings(chat_id: int | str, **updates) -> dict:
    """Update moderation settings for a specific chat_id or 'GLOBAL' and persist to Sheets."""
    cid = str(chat_id)
    current = get_chat_mod_settings(cid, force_refresh=True)
    current.update(updates)
    now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")

    row_values = [
        cid,
        "TRUE" if current["links_admin_only"] else "FALSE",
        "TRUE" if current["harassment_proof"] else "FALSE",
        "TRUE" if current["nude_proof"] else "FALSE",
        "TRUE" if current["media_lock"] else "FALSE",
        str(current["auto_mute_strikes"]),
        "TRUE" if current["warn_in_chat"] else "FALSE",
        now_str,
        "TRUE" if current.get("homework_mode") else "FALSE",
    ]
    try:
        ws = _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
        hdr_row, hdr, rows = _read_table(ws, "Chat ID", _MOD_SETTINGS_HEADERS)
        if getattr(ws, "col_count", 9) < 9:
            ws.add_cols(9 - ws.col_count)
        if len(hdr) == 8:
            ws.update_cell(hdr_row, 9, "Homework Mode")
        updated = False
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == cid:
                ws.update(values=[row_values], range_name=f"A{idx}:I{idx}")
                updated = True
                break
        if not updated:
            ws.append_row(row_values, value_input_option="USER_ENTERED")
    except Exception as e:
        print(f"[sheets] update_chat_mod_settings failed: {e}")

    if cid == "GLOBAL":
        _mod_settings_cache.clear()
    else:
        _mod_settings_cache[cid] = (time.time(), dict(current))
    return current


def log_moderation_event(
    chat_id: int,
    chat_title: str,
    user_id: int | None,
    username: str,
    category: str,
    action: str,
    reason: str,
    snippet: str = "",
):
    """Append a moderation audit row (best-effort, never raises)."""
    try:
        ws = _ensure_tab(_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS)
        ts = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        safe_snippet = (snippet or "")[:120].replace("\n", " ")
        ws.append_row(
            [
                ts,
                str(chat_id),
                chat_title or str(chat_id),
                str(user_id or ""),
                username or "",
                category,
                action,
                reason[:150],
                safe_snippet,
            ],
            value_input_option="USER_ENTERED",
        )
    except Exception as e:
        print(f"[sheets] log_moderation_event failed: {e}")


def get_recent_mod_logs(limit: int = 10) -> list[dict]:
    """Return up to `limit` most recent moderation log records."""
    try:
        ws = _ensure_tab(_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS)
        records = _table_records(ws, "Timestamp", _MOD_LOGS_HEADERS)
        return records[-limit:][::-1]
    except Exception as e:
        print(f"[sheets] get_recent_mod_logs failed: {e}")
        return []


def log_admin_action(
    admin_id: int | str | None,
    admin_name: str,
    action: str,
    target: str = "",
    details: str = "",
    result: str = "OK",
):
    """Append an administrator audit log entry to the Admin Logs tab (best-effort, never raises)."""
    try:
        ws = _ensure_tab(_ADMIN_LOGS_SHEET, _ADMIN_LOGS_HEADERS)
        ts = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        safe_details = (details or "").replace("\n", " ")[:180]
        ws.append_row(
            [
                ts,
                str(admin_id or ""),
                (admin_name or "")[:80],
                (action or "")[:40],
                (target or "").replace("\n", " ")[:120],
                safe_details,
                (result or "OK")[:60],
            ],
            value_input_option="USER_ENTERED",
        )
    except Exception as e:
        print(f"[sheets] log_admin_action failed: {e}")


def get_recent_admin_logs(limit: int = 12) -> list[dict]:
    """Return up to `limit` most recent administrator audit log records."""
    try:
        ws = _ensure_tab(_ADMIN_LOGS_SHEET, _ADMIN_LOGS_HEADERS)
        records = _table_records(ws, "Timestamp", _ADMIN_LOGS_HEADERS)
        return records[-limit:][::-1]
    except Exception as e:
        print(f"[sheets] get_recent_admin_logs failed: {e}")
        return []


# ─── Safety Reports Queue & Anti-Edit Hashes ──────────────────────────────────


def create_safety_report(
    chat_id: int,
    chat_title: str,
    category: str,
    user_id: int | None,
    username: str,
    message_id: int,
    media_type: str,
    file_id: str,
    image_hash: str,
    reason: str,
    status: str = "Pending",
) -> str:
    """Create a safety report row in Safety Reports and return its short Report ID."""
    import uuid
    now_mmt = _mmt_now()
    rid = f"R{now_mmt.strftime('%m%d')}{uuid.uuid4().hex[:5].upper()}"
    ts = now_mmt.strftime("%Y-%m-%d %I:%M:%S %p MMT")
    try:
        ws = _ensure_tab(_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS)
        ws.append_row(
            [
                rid,
                ts,
                str(chat_id),
                (chat_title or str(chat_id))[:80],
                category or "General",
                str(user_id or ""),
                username or "",
                str(message_id),
                media_type or "media",
                file_id or "",
                image_hash or "",
                (reason or "")[:180],
                status,
                "",
                "",
            ],
            value_input_option="USER_ENTERED",
        )
    except Exception as e:
        print(f"[sheets] create_safety_report failed: {e}")
    return rid


def get_safety_reports(
    status_filter: str | None = None, limit: int = 30
) -> list[dict]:
    """Return safety report rows (newest first), optionally filtered by Status."""
    try:
        ws = _ensure_tab(_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS)
        records = _table_records(ws, "Report ID", _SAFETY_REPORTS_HEADERS)
        out = []
        target = (status_filter or "").strip().lower()
        for r in records:
            if not str(r.get("Report ID", "")).strip():
                continue
            st = str(r.get("Status", "")).strip().lower()
            if target and st != target:
                continue
            out.append(r)
        return out[::-1][:limit]
    except Exception as e:
        print(f"[sheets] get_safety_reports failed: {e}")
        return []


def get_safety_report_by_id(report_id: str) -> dict | None:
    """Return single report dict matching `report_id`, or None."""
    target = (report_id or "").strip().upper()
    if not target:
        return None
    try:
        ws = _ensure_tab(_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS)
        hdr_row, headers, rows = _read_table(ws, "Report ID", _SAFETY_REPORTS_HEADERS)
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip().upper() == target:
                rec = {h: (row[i] if i < len(row) else "") for i, h in enumerate(headers)}
                rec["row_num"] = idx
                return rec
    except Exception as e:
        print(f"[sheets] get_safety_report_by_id({report_id}) failed: {e}")
    return None


def resolve_safety_report(
    report_id: str, new_status: str, admin_name: str
) -> dict | None:
    """Update Status, Reviewed By, Reviewed At on a Safety Reports row."""
    target = (report_id or "").strip().upper()
    if not target:
        return None
    try:
        ws = _ensure_tab(_SAFETY_REPORTS_SHEET, _SAFETY_REPORTS_HEADERS)
        hdr_row, headers, rows = _read_table(ws, "Report ID", _SAFETY_REPORTS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip().upper() == target:
                r_list = list(row)
                while len(r_list) < len(_SAFETY_REPORTS_HEADERS):
                    r_list.append("")
                r_list[12] = new_status
                r_list[13] = admin_name
                r_list[14] = now_str
                ws.update(values=[r_list], range_name=f"A{idx}:O{idx}", value_input_option="USER_ENTERED")
                return {h: (r_list[i] if i < len(r_list) else "") for i, h in enumerate(_SAFETY_REPORTS_HEADERS)}
    except Exception as e:
        print(f"[sheets] resolve_safety_report({report_id}) failed: {e}")
    return None


def get_nsfw_phashes() -> set[str]:
    """Return known admin-confirmed NSFW 64-bit dHashes for $0-cost instant re-upload blocking."""
    from lib import state
    if state.is_distributed_enabled():
        cached = state.kv_get_json("mod:nsfw_phashes")
        if isinstance(cached, list):
            return {str(h).strip().lower() for h in cached if h}
    raw = get_setting("mod_nsfw_phashes", "")
    hashes = {h.strip().lower() for h in raw.split(",") if h.strip()}
    if state.is_distributed_enabled() and hashes:
        state.kv_set_json("mod:nsfw_phashes", sorted(hashes), ex=86400)
    return hashes


def add_nsfw_phash(dhash: str):
    """Persist an admin-confirmed NSFW perceptual hash at $0 cost."""
    h = (dhash or "").strip().lower()
    if not h or len(h) < 8:
        return
    hashes = get_nsfw_phashes()
    if h not in hashes:
        hashes.add(h)
        sorted_h = sorted(hashes)[-100:]
        set_setting("mod_nsfw_phashes", ", ".join(sorted_h))
        from lib import state
        if state.is_distributed_enabled():
            state.kv_set_json("mod:nsfw_phashes", sorted_h, ex=86400)


def get_known_receipt_hashes() -> list[dict]:
    """Return recent receipt perceptual hashes for anti-duplicate/anti-crop screening."""
    from lib import state
    if state.is_distributed_enabled():
        kv_list = state.kv_get_json("don:receipt_phashes")
        if isinstance(kv_list, list):
            return kv_list
    try:
        ws = _ensure_tab(_RECEIPT_HASHES_SHEET, _RECEIPT_HASHES_HEADERS)
        recs = _table_records(ws, "Timestamp", _RECEIPT_HASHES_HEADERS)
        out = [
            {
                "student_id": r.get("Student ID", ""),
                "tx_id": r.get("Transaction ID", ""),
                "dhash": r.get("Full dHash", ""),
                "center_dhash": r.get("Center dHash", ""),
            }
            for r in recs
            if r.get("Full dHash")
        ]
        if state.is_distributed_enabled() and out:
            state.kv_set_json("don:receipt_phashes", out[-500:], ex=86400)
        return out
    except Exception:
        return []


def save_receipt_hash(
    student_id: str,
    tx_id: str,
    dhash: str,
    center_dhash: str,
    edit_flags: str,
    user_id: int,
):
    """Save receipt perceptual hash to Receipt Hashes sheet & Redis KV."""
    if not dhash:
        return
    ts = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
    try:
        ws = _ensure_tab(_RECEIPT_HASHES_SHEET, _RECEIPT_HASHES_HEADERS)
        ws.append_row(
            [
                ts,
                student_id or "",
                tx_id or "",
                dhash,
                center_dhash or dhash,
                edit_flags or "None",
                str(user_id or ""),
            ],
            value_input_option="USER_ENTERED",
        )
    except Exception as e:
        print(f"[sheets] save_receipt_hash failed: {e}")
    from lib import state
    if state.is_distributed_enabled():
        cur = state.kv_get_json("don:receipt_phashes")
        lst = cur if isinstance(cur, list) else []
        lst.append(
            {
                "student_id": student_id or "",
                "tx_id": tx_id or "",
                "dhash": dhash,
                "center_dhash": center_dhash or dhash,
            }
        )
        state.kv_set_json("don:receipt_phashes", lst[-500:], ex=86400)


# ─── Students Directory & Certificate Records Ledger ──────────────────────────


def _compute_students_rows_from_ss(ss: gspread.Spreadsheet) -> list[list[str]]:
    """Aggregate unique student profiles across Donations, Certificate Records, and Users."""
    profiles: dict[str, dict] = {}
    user_names: dict[str, str] = {}

    try:
        ws_u = _ensure_tab(_USERS_SHEET, _USERS_HEADERS)
        for u in _table_records(ws_u, "User ID", _USERS_HEADERS):
            uid = str(u.get("User ID", "")).strip()
            uname = str(u.get("Username", "")).strip()
            if uid:
                user_names[uid] = uname
    except Exception:
        pass

    cert_counts_by_sid: dict[str, int] = {}
    cert_counts_by_uid: dict[str, int] = {}
    try:
        ws_c = _ensure_tab(_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS)
        for c in _table_records(ws_c, "Certificate ID", _CERTIFICATES_HEADERS):
            sid = str(c.get("Student ID", "")).strip().upper()
            uid = str(c.get("Telegram User ID", "")).strip()
            if sid:
                cert_counts_by_sid[sid] = cert_counts_by_sid.get(sid, 0) + 1
            if uid:
                cert_counts_by_uid[uid] = cert_counts_by_uid.get(uid, 0) + 1
    except Exception:
        pass

    try:
        ws_d = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
        for d in _table_records(ws_d, "Submitted At", _DONATIONS_HEADERS):
            sid = str(d.get("Student ID", "")).strip().upper()
            uid = str(d.get("Telegram User ID", "")).strip()
            key = sid or (f"TG-{uid}" if uid else "")
            if not key:
                continue
            prof = profiles.setdefault(
                key,
                {
                    "student_id": sid or key,
                    "class": "",
                    "uid": uid,
                    "full_name": "",
                    "username": user_names.get(uid, ""),
                    "confirmed_cnt": 0,
                    "pending_cnt": 0,
                    "total_ks": 0,
                    "certs_cnt": 0,
                    "last_at": "",
                    "latest_tx": "",
                },
            )
            if d.get("Class"):
                prof["class"] = str(d.get("Class", "")).strip()
            if uid and not prof["uid"]:
                prof["uid"] = uid
            sub_by = str(d.get("Submitted By", "")).strip()
            if sub_by:
                prof["full_name"] = sub_by
                if not prof["username"] and uid:
                    prof["username"] = user_names.get(uid, sub_by)

            st = str(d.get("Status", "Confirmed")).strip().lower()
            if st == "confirmed":
                prof["confirmed_cnt"] += 1
                raw_amt = str(d.get("Confirmed Amount (Ks)", "") or d.get("Entered Amount (Ks)", "0")).replace(",", "")
                try:
                    prof["total_ks"] += int(float(raw_amt or "0"))
                except Exception:
                    pass
            elif st == "pending":
                prof["pending_cnt"] += 1

            sub_at = str(d.get("Submitted At", "")).strip()
            if sub_at:
                prof["last_at"] = sub_at
            tx = str(d.get("Transaction ID", "")).strip()
            if tx:
                prof["latest_tx"] = tx
    except Exception as e:
        print(f"[sheets] _compute_students_rows_from_ss failed: {e}")

    out: list[list[str]] = []
    for key in sorted(profiles.keys()):
        p = profiles[key]
        sid_key = p["student_id"].upper()
        c_cnt = cert_counts_by_sid.get(sid_key, 0) or cert_counts_by_uid.get(p["uid"], 0)
        out.append([
            p["student_id"],
            p["class"],
            p["uid"],
            p["full_name"] or p["username"],
            p["username"],
            str(p["confirmed_cnt"]),
            str(p["pending_cnt"]),
            str(p["total_ks"]),
            str(c_cnt),
            p["last_at"],
            p["latest_tx"],
        ])
    return out


def sync_students_sheet(ss: gspread.Spreadsheet | None = None) -> int:
    """Refresh Students profile table from Donations & Certificate Records."""
    try:
        target_ss = ss or _get_spreadsheet()
        rows = _compute_students_rows_from_ss(target_ss)
        _write_decorated_tab(
            target_ss,
            _STUDENTS_SHEET,
            "🎓 Student Profiles & Contribution Summary — Students",
            [
                ["🎓 Unique Student IDs", "=COUNTA(A9:A)", "Students", "", "Registered / donating Student IDs"],
                ["✅ Students With Confirmed Donations", '=COUNTIF(F9:F, ">0")', "Students", "", "Verified by Finance/Admin"],
                ["💰 Total Confirmed Student Support (Ks)", "=SUM(H9:H)", "Ks", "", "Sum across all student accounts"],
                ["🏅 Total Certificates Earned", "=SUM(I9:I)", "Certificates", "", "Official QR-verified certificates issued"],
            ],
            _STUDENTS_HEADERS,
            rows,
            theme=_THEME_TEAL,
            plain_text_cols=(0, 2, 10),
            currency_cols=(7,),
        )
        return len(rows)
    except Exception as e:
        print(f"[sheets] sync_students_sheet failed: {e}")
        return 0


def record_certificate_issue(
    student_id: str,
    class_name: str,
    recipient_name: str,
    amount: str,
    tx_id: str,
    user_id: int | str | None,
    issuance_type: str = "Auto (Admin Confirmed)",
    issued_by: str = "",
) -> str:
    """Append an issued certificate entry to `Certificate Records` tab and return its Certificate ID."""
    import uuid
    from lib import cert
    now_mmt = _mmt_now()
    cert_id = f"YFHS-{now_mmt.strftime('%Y%m')}-{uuid.uuid4().hex[:5].upper()}"
    issued_at = now_mmt.strftime("%Y-%m-%d %I:%M:%S %p MMT")
    date_txt = cert._format_date("")
    amt_clean = _clean_int_str(amount)
    sig = cert.make_cert_signature(student_id, amt_clean, date_txt, tx_id=tx_id or "")
    verify_url = cert.build_verify_url(
        student_id=student_id or "-",
        amount=amt_clean,
        date_text=date_txt,
        tx_id=tx_id or "",
        recipient=recipient_name or student_id or "Valued Donor",
    )

    try:
        ws = _ensure_tab(_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS)
        ws.append_row(
            [
                cert_id,
                issued_at,
                student_id or "-",
                class_name or "-",
                recipient_name or student_id or "Valued Donor",
                amt_clean or "0",
                tx_id or "-",
                str(user_id or ""),
                issuance_type or "Auto (Admin Confirmed)",
                issued_by or "System",
                sig.upper(),
                verify_url,
            ],
            value_input_option="USER_ENTERED",
        )
        try:
            sync_students_sheet()
        except Exception:
            pass
    except Exception as e:
        print(f"[sheets] record_certificate_issue failed: {e}")
    return cert_id


def get_certificates_by_user(user_id: int) -> list[dict]:
    """Return issued certificate records belonging to Telegram `user_id` (newest first)."""
    if not user_id:
        return []
    try:
        ws = _ensure_tab(_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS)
        recs = _table_records(ws, "Certificate ID", _CERTIFICATES_HEADERS)
        uid_s = str(user_id).strip()
        mine = [r for r in recs if str(r.get("Telegram User ID", "")).strip() == uid_s]
        return mine[::-1]
    except Exception as e:
        print(f"[sheets] get_certificates_by_user({user_id}) failed: {e}")
        return []


def get_all_certificate_records(limit: int = 100) -> list[dict]:
    """Return recent rows from Certificate Records (newest first)."""
    try:
        ws = _ensure_tab(_CERTIFICATES_SHEET, _CERTIFICATES_HEADERS)
        recs = _table_records(ws, "Certificate ID", _CERTIFICATES_HEADERS)
        return [r for r in recs if str(r.get("Certificate ID", "")).strip()][::-1][:limit]
    except Exception as e:
        print(f"[sheets] get_all_certificate_records failed: {e}")
        return []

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

_DONATIONS_SHEET    = "Donations"
_ADMINS_SHEET       = "Admins"
_ACCOUNTS_SHEET     = "Payment Accounts"
_SETTINGS_SHEET     = "Settings"
_USERS_SHEET        = "Users"
_CHATS_SHEET        = "Monitored Chats"
_MOD_SETTINGS_SHEET = "Moderation Settings"
_MOD_LOGS_SHEET     = "Moderation Logs"

_SETTINGS_TTL = 120.0
_MOD_SETTINGS_TTL = 60.0
_ADMINS_TTL = 60.0

_client: gspread.Client | None = None
_spreadsheet: gspread.Spreadsheet | None = None
_settings_cache: dict | None = None
_settings_cache_ts: float = 0.0
_donations_header_checked: bool = False
_known_chats_cache: dict[str, tuple[str, str, str]] = {}
_mod_settings_cache: dict[str, tuple[float, dict]] = {}
_sheet_admin_ids_cache: set[int] | None = None
_sheet_admin_cache_ts: float = 0.0
_ensured_month_tabs: set[str] = set()

_DONATIONS_HEADERS = [
    "Submitted At", "Student ID", "Class", "Payment Method",
    "Entered Amount (Ks)", "SS Amount (Ks)",
    "Transaction Date & Time", "From Account", "To Account",
    "Transaction ID", "Screenshot Link", "Submitted By", "Telegram User ID",
    "Amount Match", "Status", "Confirmed Amount (Ks)", "Confirmed By", "Confirmed At",
]

_ADMINS_HEADERS = [
    "Admin User ID", "Full Name", "Username", "Role",
    "Status", "Added At", "Added By", "Notes",
]

_MOD_SETTINGS_HEADERS = [
    "Chat ID", "Links Admin Only", "Harassment Proof", "Nude Proof",
    "Media Lock", "Auto Mute Strikes", "Warn In Chat", "Updated At",
    "Homework Mode",
]

_CHATS_HEADERS = ["Chat ID", "Title", "Type", "Status", "Updated At", "Category"]
_USERS_HEADERS = ["User ID", "Username", "First Seen", "Session State"]
_SETTINGS_HEADERS = ["Key", "Value"]
_MOD_LOGS_HEADERS = [
    "Timestamp", "Chat ID", "Chat Title", "User ID",
    "Username", "Category", "Action", "Reason", "Snippet",
]

CHAT_CATEGORIES = ("Primary", "Middle", "High", "Schoolwide", "Teachers")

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
    global _sheet_admin_ids_cache, _sheet_admin_cache_ts
    _settings_cache = None
    _settings_cache_ts = 0.0
    _donations_header_checked = False
    _known_chats_cache.clear()
    _mod_settings_cache.clear()
    _sheet_admin_ids_cache = None
    _sheet_admin_cache_ts = 0.0
    _ensured_month_tabs.clear()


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


def get_sheet(name: str) -> gspread.Worksheet:
    return _get_spreadsheet().worksheet(name)


def _ensure_tab(name: str, headers: list[str]) -> gspread.Worksheet:
    """Create a sheet tab with headers if it doesn't exist."""
    ss = _get_spreadsheet()
    try:
        return ss.worksheet(name)
    except gspread.WorksheetNotFound:
        ws = ss.add_worksheet(title=name, rows=1000, cols=max(len(headers), 4))
        ws.append_row(headers, value_input_option="USER_ENTERED")
        return ws


# Ordered list of supported payment methods and their column names
_METHODS = ["KBZ", "Wave", "NUG"]
_ACCOUNTS_HEADERS = [
    "Class",
    "KBZ Name", "KBZ Number",
    "Wave Name", "Wave Number",
    "NUG Name",  "NUG Number",
    "Active",
]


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
    all_rows = ws.get_all_values()
    if not all_rows:
        return 1, list(default_headers), []
    target = anchor_header.strip().lower()
    for idx, r in enumerate(all_rows[:25]):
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


def setup_sheets():
    """Ensure all required tabs, upgraded headers, Admins tab, monthly sheets, and uniform decoration exist."""
    ss = _get_spreadsheet()
    ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
    _ensure_donations_n_header(ws_don)

    _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
    _ensure_tab(_ACCOUNTS_SHEET, _ACCOUNTS_HEADERS)
    _ensure_tab(_SETTINGS_SHEET, _SETTINGS_HEADERS)
    _ensure_tab(_USERS_SHEET, _USERS_HEADERS)
    _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
    _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
    _ensure_tab(_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS)

    # Remove default empty Sheet1 tab if present
    try:
        ws_blank = ss.worksheet("Sheet1")
        if len(ss.worksheets()) > 1:
            vals = ws_blank.get_all_values()
            if not vals or not any(any(str(c).strip() for c in r) for r in vals):
                ss.del_worksheet(ws_blank)
    except Exception:
        pass

    try:
        seed_env_admins()
    except Exception as e:
        print(f"[sheets] seed_env_admins skipped: {e}")
    try:
        decorate_all_sheets()
    except Exception as e:
        print(f"[sheets] decorate_all_sheets skipped: {e}")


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


def _row_to_donation_dict(headers: list[str], row: list[str], row_num: int | None = None) -> dict:
    rec = {}
    for i, h in enumerate(headers):
        rec[h] = row[i] if i < len(row) else ""
    # Legacy rows (pre-15 columns) with blank Status count as Confirmed unless marked Pending/Rejected
    if not str(rec.get("Status", "")).strip():
        rec["Status"] = "Confirmed"
    if not str(rec.get("Confirmed Amount (Ks)", "")).strip() and rec["Status"] == "Confirmed":
        rec["Confirmed Amount (Ks)"] = rec.get("Entered Amount (Ks)", "") or rec.get("SS Amount (Ks)", "")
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
) -> bool:
    """Append one donation row (18 columns A-R) to Donations and sync its monthly sheet."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        now_mmt = _mmt_now()
        sub_ts = submitted_at or now_mmt.strftime("%Y-%m-%d %I:%M:%S %p MMT")

        match_msg = (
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
            confirmed_amount if confirmed_amount else (rec.get("Entered Amount (Ks)") or rec.get("SS Amount (Ks)") or "0")
        )
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")

        row[13] = f"Admin အတည်ပြုပြီး ({int(final_amt):,} Ks)"
        row[14] = "Confirmed"
        row[15] = final_amt
        row[16] = admin_label
        row[17] = now_str

        ws.update(values=[row], range_name=f"A{row_num}:R{row_num}", value_input_option="USER_ENTERED")
        ym = _parse_donation_year_month(rec.get("Submitted At", ""))
        if ym:
            sync_month_sheet(ym[0], ym[1])
        else:
            ensure_current_month_sheet()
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

        ws.update(values=[row], range_name=f"A{row_num}:R{row_num}", value_input_option="USER_ENTERED")
        ym = _parse_donation_year_month(rec.get("Submitted At", ""))
        if ym:
            sync_month_sheet(ym[0], ym[1])
        else:
            ensure_current_month_sheet()
        return _row_to_donation_dict(_DONATIONS_HEADERS, row, row_num=row_num)
    except Exception as e:
        print(f"[sheets] reject_donation({row_num}) failed: {e}")
        return None


# ─── Payment Accounts ─────────────────────────────────────────────────────────

def get_all_classes(active_only: bool = True) -> list[str]:
    """
    Returns ordered, deduplicated list of classes listed in Payment Accounts.
    When active_only=True, only returns classes marked Active with at least
    one configured payment account number so students only pick valid classes.
    """
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        records = _table_records(ws, "Class", _ACCOUNTS_HEADERS)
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
                has_method = any(str(r.get(f"{m} Number", "")).strip() for m in _METHODS) or bool(str(r.get("Account Number", "")).strip())
                if not has_method:
                    continue
            seen.add(cls)
            classes.append(cls)
        return classes
    except Exception as e:
        print(f"[sheets] get_all_classes failed: {e}")
        return []


def _row_for_class(class_name: str) -> dict | None:
    """Return the single sheet row dict for a given class, or None."""
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        records = _table_records(ws, "Class", _ACCOUNTS_HEADERS)
        for r in records:
            if str(r.get("Class", "")).strip() == class_name.strip():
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
    name   = str(row.get(f"{m} Name",   "")).strip()
    number = str(row.get(f"{m} Number", "")).strip()
    if not number:
        return None
    return {
        "class":          class_name,
        "method":         m,
        "account_name":   name,
        "account_number": number,
    }


def get_all_accounts() -> list[dict]:
    """Returns all payment account rows (for admin /accounts command)."""
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        return _table_records(ws, "Class", _ACCOUNTS_HEADERS)
    except Exception as e:
        print(f"[sheets] get_all_accounts failed: {e}")
        return []


# ─── Settings ─────────────────────────────────────────────────────────────────

def get_settings(force_refresh: bool = False) -> dict:
    """
    Reads the Settings tab and returns a dict of {key: value}.
    Cached with a short TTL. Returns {} on failure.
    """
    global _settings_cache, _settings_cache_ts
    now = time.time()
    if not force_refresh and _settings_cache is not None and (now - _settings_cache_ts) < _SETTINGS_TTL:
        return _settings_cache
    try:
        ws = get_sheet(_SETTINGS_SHEET)
        records = _table_records(ws, "Key", _SETTINGS_HEADERS)
        _settings_cache = {
            str(r.get("Key", "")).strip(): str(r.get("Value", "")).strip()
            for r in records if r.get("Key")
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


def _aggregate_stats(prefix: str, key_name: str) -> dict:
    """Aggregate confirmed donation stats (plus pending count/total) where Submitted At starts with prefix."""
    base = {
        key_name: prefix,
        "total_count": 0,
        "total_entered_ks": 0,
        "pending_count": 0,
        "pending_ks": 0,
        "by_class": {},
        "by_method": {"KBZ": 0, "Wave": 0, "NUG": 0},
    }
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        hdr_row, headers, rows = _read_table(ws, "Submitted At", _DONATIONS_HEADERS)
        if len(rows) <= hdr_row:
            return base

        for idx, r in enumerate(rows[hdr_row:], start=hdr_row + 1):
            rec = _row_to_donation_dict(headers, r, row_num=idx)
            submitted = str(rec.get("Submitted At", ""))
            if not submitted.startswith(prefix):
                continue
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

            raw_conf = str(rec.get("Confirmed Amount (Ks)", "") or rec.get("Entered Amount (Ks)", "0")).replace(",", "")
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

def register_or_update_admin(
    user_id: int,
    full_name: str = "",
    username: str = "",
    role: str = "Admin",
    status: str = "active",
    added_by: str = "system",
    notes: str = "",
) -> bool:
    """Upsert an admin user record into the Admins sheet."""
    global _sheet_admin_ids_cache, _sheet_admin_cache_ts
    uid_str = str(user_id).strip()
    if not uid_str.isdigit():
        return False
    try:
        ws = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
        hdr_row, _, rows = _read_table(ws, "Admin User ID", _ADMINS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip() == uid_str:
                new_row = [
                    uid_str,
                    full_name or (row[1] if len(row) > 1 else ""),
                    username or (row[2] if len(row) > 2 else ""),
                    role or (row[3] if len(row) > 3 else "Admin"),
                    status or (row[4] if len(row) > 4 else "active"),
                    row[5] if len(row) > 5 and row[5] else now_str,
                    row[6] if len(row) > 6 and row[6] else added_by,
                    notes or (row[7] if len(row) > 7 else ""),
                ]
                ws.update(values=[new_row], range_name=f"A{idx}:H{idx}", value_input_option="USER_ENTERED")
                _sheet_admin_ids_cache = None
                _sheet_admin_cache_ts = 0.0
                return True
        ws.append_row(
            [uid_str, full_name, username, role, status, now_str, added_by, notes],
            value_input_option="USER_ENTERED",
        )
        _sheet_admin_ids_cache = None
        _sheet_admin_cache_ts = 0.0
        return True
    except Exception as e:
        print(f"[sheets] register_or_update_admin failed: {e}")
        return False


def get_admins(active_only: bool = True) -> list[dict]:
    """Return admin records stored in the Admins sheet."""
    try:
        ws = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
        records = _table_records(ws, "Admin User ID", _ADMINS_HEADERS)
        if active_only:
            records = [
                r for r in records
                if str(r.get("Status", "active")).strip().lower() in ("active", "true", "yes", "1", "")
            ]
        return records
    except Exception as e:
        print(f"[sheets] get_admins failed: {e}")
        return []


def _get_sheet_admin_id_set() -> set[int]:
    global _sheet_admin_ids_cache, _sheet_admin_cache_ts
    now = time.time()
    if _sheet_admin_ids_cache is not None and (now - _sheet_admin_cache_ts) < _ADMINS_TTL:
        return _sheet_admin_ids_cache
    ids: set[int] = set()
    try:
        for r in get_admins(active_only=True):
            raw_id = str(r.get("Admin User ID", "")).strip()
            if raw_id.isdigit():
                ids.add(int(raw_id))
    except Exception:
        pass
    _sheet_admin_ids_cache = ids
    _sheet_admin_cache_ts = now
    return ids


def is_sheet_admin(user_id: int) -> bool:
    return user_id in _get_sheet_admin_id_set()


def get_all_admin_ids(include_env: bool = True) -> list[int]:
    """Return sorted unique active admin IDs (config.ADMIN_IDS + Admins Google Sheet)."""
    ids: set[int] = set(config.ADMIN_IDS) if include_env else set()
    ids.update(_get_sheet_admin_id_set())
    return sorted(ids)


def seed_env_admins():
    """Ensure every admin in config.ADMIN_IDS has a row in the Admins tab."""
    user_lookup: dict[str, str] = {}
    try:
        ws_u = get_sheet(_USERS_SHEET)
        hdr_row, _, u_rows = _read_table(ws_u, "User ID", _USERS_HEADERS)
        for row in u_rows[hdr_row:]:
            if row and str(row[0]).strip().isdigit():
                user_lookup[str(row[0]).strip()] = str(row[1]).strip() if len(row) > 1 else ""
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


def _compute_monthly_summary_from_records(records: list[dict]) -> dict:
    """Calculate confirmed totals + KBZ/Wave/NUG breakdown + pending/rejected counts from rows."""
    summary = {
        "monthly_total_ks": 0,
        "kbz_total_ks": 0,
        "wave_total_ks": 0,
        "nug_total_ks": 0,
        "confirmed_count": 0,
        "pending_count": 0,
        "pending_ks": 0,
        "rejected_count": 0,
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
        conf_amt = int(_clean_int_str(rec.get("Confirmed Amount (Ks)") or rec.get("Entered Amount (Ks)") or "0"))
        summary["confirmed_count"] += 1
        summary["monthly_total_ks"] += conf_amt
        mk = _normalize_method_key(str(rec.get("Payment Method", "")))
        if mk == "KBZ":
            summary["kbz_total_ks"] += conf_amt
        elif mk == "Wave":
            summary["wave_total_ks"] += conf_amt
        elif mk == "NUG":
            summary["nug_total_ks"] += conf_amt
    return summary


_THEME_EMERALD = {
    "banner_bg": {"red": 0.11, "green": 0.26, "blue": 0.20},
    "subhdr_bg": {"red": 0.85, "green": 0.94, "blue": 0.88},
    "kpi_bg": {"red": 0.92, "green": 0.97, "blue": 0.93},
    "tblhdr_bg": {"red": 0.13, "green": 0.35, "blue": 0.53},
    "tab_color": {"red": 0.16, "green": 0.50, "blue": 0.35},
}

_THEME_TEAL = {
    "banner_bg": {"red": 0.09, "green": 0.31, "blue": 0.39},
    "subhdr_bg": {"red": 0.84, "green": 0.93, "blue": 0.96},
    "kpi_bg": {"red": 0.92, "green": 0.97, "blue": 0.99},
    "tblhdr_bg": {"red": 0.12, "green": 0.34, "blue": 0.49},
    "tab_color": {"red": 0.14, "green": 0.48, "blue": 0.58},
}

_THEME_NAVY = {
    "banner_bg": {"red": 0.13, "green": 0.22, "blue": 0.38},
    "subhdr_bg": {"red": 0.86, "green": 0.90, "blue": 0.97},
    "kpi_bg": {"red": 0.93, "green": 0.95, "blue": 0.99},
    "tblhdr_bg": {"red": 0.18, "green": 0.30, "blue": 0.52},
    "tab_color": {"red": 0.22, "green": 0.36, "blue": 0.62},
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
    currency_cols: tuple[int, ...] = (),
    plain_text_cols: tuple[int, ...] = (),
):
    """Apply consistent monthly-report styling, borders, KPI formatting, zebra striping, and auto widths."""
    sheet_id = getattr(ws, "id", None)
    if sheet_id is None or not hasattr(ss, "batch_update"):
        return

    banner_cols = max(num_cols, 5)
    summary_end_row = 2 + summary_count  # 1-based inclusive
    border_thin = {"style": "SOLID", "color": {"red": 0.80, "green": 0.86, "blue": 0.84}}
    table_end_row = header_row_num + max(len(data_rows), 1)

    try:
        requests = [
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "tabColor": theme["tab_color"],
                        "gridProperties": {"frozenRowCount": header_row_num},
                    },
                    "fields": "tabColor,gridProperties.frozenRowCount",
                }
            },
            # Row heights
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 0, "endIndex": 1},
                    "properties": {"pixelSize": 34},
                    "fields": "pixelSize",
                }
            },
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": header_row_num - 1, "endIndex": header_row_num},
                    "properties": {"pixelSize": 30},
                    "fields": "pixelSize",
                }
            },
            # Row 1: Banner
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": banner_cols},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": theme["banner_bg"],
                            "textFormat": {"bold": True, "fontSize": 12, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                            "verticalAlignment": "MIDDLE",
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                }
            },
            # Row 2: Summary Sub-Header
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 0, "endColumnIndex": banner_cols},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": theme["subhdr_bg"],
                            "textFormat": {"bold": True, "fontSize": 10, "foregroundColor": {"red": 0.10, "green": 0.16, "blue": 0.13}},
                            "verticalAlignment": "MIDDLE",
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                }
            },
            # Summary Block Borders & Numbers
            {
                "updateBorders": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": summary_end_row, "startColumnIndex": 0, "endColumnIndex": 5},
                    "top": border_thin,
                    "bottom": border_thin,
                    "left": border_thin,
                    "right": border_thin,
                    "innerHorizontal": border_thin,
                    "innerVertical": border_thin,
                }
            },
            # Table Header Row
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": header_row_num - 1, "endRowIndex": header_row_num, "startColumnIndex": 0, "endColumnIndex": num_cols},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": theme["tblhdr_bg"],
                            "textFormat": {"bold": True, "fontSize": 10, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                            "verticalAlignment": "MIDDLE",
                            "horizontalAlignment": "LEFT",
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,horizontalAlignment)",
                }
            },
            # Table Data Grid Borders
            {
                "updateBorders": {
                    "range": {"sheetId": sheet_id, "startRowIndex": header_row_num - 1, "endRowIndex": table_end_row, "startColumnIndex": 0, "endColumnIndex": num_cols},
                    "top": border_thin,
                    "bottom": border_thin,
                    "left": border_thin,
                    "right": border_thin,
                    "innerHorizontal": border_thin,
                    "innerVertical": border_thin,
                }
            },
        ]

        if summary_count >= 1:
            # Highlight first KPI row (Row 3)
            requests.append({
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 3, "startColumnIndex": 0, "endColumnIndex": 5},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": theme["kpi_bg"],
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            })
            # Number format for summary values & counts (cols B & D)
            for sc in (1, 3):
                requests.append({
                    "repeatCell": {
                        "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": summary_end_row, "startColumnIndex": sc, "endColumnIndex": sc + 1},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                })

        # Currency formatting on data columns
        for c_idx in currency_cols:
            if c_idx < num_cols:
                requests.append({
                    "repeatCell": {
                        "range": {"sheetId": sheet_id, "startRowIndex": header_row_num, "endRowIndex": table_end_row, "startColumnIndex": c_idx, "endColumnIndex": c_idx + 1},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}, "horizontalAlignment": "RIGHT"}},
                        "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                    }
                })

        # Plain-text format (e.g. phone numbers with leading 0)
        for p_idx in plain_text_cols:
            if p_idx < num_cols:
                requests.append({
                    "repeatCell": {
                        "range": {"sheetId": sheet_id, "startRowIndex": header_row_num, "endRowIndex": table_end_row + 50, "startColumnIndex": p_idx, "endColumnIndex": p_idx + 1},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "TEXT"}}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                })

        # Zebra rows + Status badge highlighting
        for offset, row_vals in enumerate(data_rows):
            r_idx = header_row_num + offset
            bg = {"red": 0.965, "green": 0.980, "blue": 0.992} if offset % 2 == 1 else {"red": 1.0, "green": 1.0, "blue": 1.0}
            requests.append({
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": r_idx, "endRowIndex": r_idx + 1, "startColumnIndex": 0, "endColumnIndex": num_cols},
                    "cell": {"userEnteredFormat": {"backgroundColor": bg, "verticalAlignment": "MIDDLE"}},
                    "fields": "userEnteredFormat(backgroundColor,verticalAlignment)",
                }
            })
            if status_col_idx is not None and status_col_idx < num_cols:
                st_val = str(row_vals[status_col_idx] if status_col_idx < len(row_vals) else "").strip().lower()
                badge_style = None
                if st_val in ("confirmed", "active", "true"):
                    badge_style = ({"red": 0.82, "green": 0.98, "blue": 0.90}, {"red": 0.02, "green": 0.37, "blue": 0.27})
                elif st_val == "pending":
                    badge_style = ({"red": 0.99, "green": 0.95, "blue": 0.78}, {"red": 0.57, "green": 0.25, "blue": 0.05})
                elif st_val in ("rejected", "removed", "kicked", "left", "false"):
                    badge_style = ({"red": 0.99, "green": 0.89, "blue": 0.89}, {"red": 0.60, "green": 0.11, "blue": 0.11})
                if badge_style:
                    requests.append({
                        "repeatCell": {
                            "range": {"sheetId": sheet_id, "startRowIndex": r_idx, "endRowIndex": r_idx + 1, "startColumnIndex": status_col_idx, "endColumnIndex": status_col_idx + 1},
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": badge_style[0],
                                    "textFormat": {"bold": True, "foregroundColor": badge_style[1]},
                                    "horizontalAlignment": "CENTER",
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                        }
                    })

        # Auto-resize all visible columns cleanly
        requests.append({
            "autoResizeDimensions": {
                "dimensions": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 0, "endIndex": max(num_cols, 5)}
            }
        })
        ss.batch_update({"requests": requests})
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
    currency_cols: tuple[int, ...] = (),
    plain_text_cols: tuple[int, ...] = (),
    min_rows: int = 200,
) -> tuple[bool, gspread.Worksheet]:
    """Rewrite a worksheet cleanly using unified Banner + KPI Summary + Styled Header + Data layout."""
    now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
    num_cols = max(len(headers), 5)
    grid: list[list[str]] = [
        [banner_title, "Time Zone: MMT (UTC+6:30)", "", "Last Synced", now_str],
        ["Summary Category", "Value / Total", "Unit", "Count / Details", "Description"],
    ] + summary_rows + [
        [""],
        list(headers),
    ] + data_rows

    header_row_num = 2 + len(summary_rows) + 2  # row1 + row2 + summaries + spacer + headerRow
    created = False
    try:
        ws = ss.worksheet(tab_title)
    except gspread.WorksheetNotFound:
        ws = ss.add_worksheet(title=tab_title, rows=max(min_rows, len(grid) + 50), cols=num_cols)
        created = True

    if getattr(ws, "col_count", num_cols) < num_cols:
        ws.add_cols(num_cols - ws.col_count)

    # Set plain-text number format first on phone columns so leading 0s survive USER_ENTERED
    sheet_id = getattr(ws, "id", None)
    if sheet_id is not None and hasattr(ss, "batch_update") and plain_text_cols:
        try:
            pre_reqs = [
                {
                    "repeatCell": {
                        "range": {"sheetId": sheet_id, "startRowIndex": header_row_num, "endRowIndex": header_row_num + max(len(data_rows), 20), "startColumnIndex": p_idx, "endColumnIndex": p_idx + 1},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "TEXT"}}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                }
                for p_idx in plain_text_cols if p_idx < num_cols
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
    _apply_sheet_theme(
        ss=ss,
        ws=ws,
        header_row_num=header_row_num,
        summary_count=len(summary_rows),
        num_cols=len(headers),
        data_rows=data_rows,
        theme=theme,
        status_col_idx=status_col_idx,
        currency_cols=currency_cols,
        plain_text_cols=plain_text_cols,
    )
    return created, ws


def _donation_summary_rows(start_row: int = 11) -> list[list[str]]:
    return [
        ["💰 Total Confirmed Donations", f'=SUMIFS(P{start_row}:P, O{start_row}:O, "Confirmed")', "Ks", f'=COUNTIF(O{start_row}:O, "Confirmed")', "Admin-confirmed donations total"],
        ["💙 KBZPay Total (Confirmed)", f'=SUMIFS(P{start_row}:P, D{start_row}:D, "KBZ*", O{start_row}:O, "Confirmed")', "Ks", f'=COUNTIFS(D{start_row}:D, "KBZ*", O{start_row}:O, "Confirmed")', "KBZPay confirmed total"],
        ["💜 WavePay Total (Confirmed)", f'=SUMIFS(P{start_row}:P, D{start_row}:D, "Wave*", O{start_row}:O, "Confirmed")', "Ks", f'=COUNTIFS(D{start_row}:D, "Wave*", O{start_row}:O, "Confirmed")', "WavePay confirmed total"],
        ["🟡 NUGPay Total (Confirmed)", f'=SUMIFS(P{start_row}:P, D{start_row}:D, "NUG*", O{start_row}:O, "Confirmed")', "Ks", f'=COUNTIFS(D{start_row}:D, "NUG*", O{start_row}:O, "Confirmed")', "NUGPay confirmed total"],
        ["⏳ Pending Verification", f'=SUMIFS(E{start_row}:E, O{start_row}:O, "Pending")', "Ks", f'=COUNTIF(O{start_row}:O, "Pending")', "Awaiting admin approval"],
        ["❌ Rejected", f'=SUMIFS(E{start_row}:E, O{start_row}:O, "Rejected")', "Ks", f'=COUNTIF(O{start_row}:O, "Rejected")', "Rejected submissions"],
    ]


def _normalize_myanmar_phone_display(val: str) -> str:
    s = str(val or "").strip()
    if len(s) == 10 and s.isdigit() and s.startswith("9"):
        return "0" + s
    return s


def decorate_all_sheets() -> list[str]:
    """
    Upgrade and decorate EVERY sheet tab (Donations, Admins, Monthly tabs, Payment Accounts,
    Users, Monitored Chats, Moderation Settings, Moderation Logs, Settings) using the unified
    Banner + KPI Summary + Styled Table format.
    """
    global _donations_header_checked
    ss = _get_spreadsheet()
    decorated: list[str] = []

    # 1. Master Donations (Start to End, 18 cols, same KPI layout as monthly tabs)
    ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
    _ensure_donations_n_header(ws_don)
    d_hdr_row, d_headers, d_rows = _read_table(ws_don, "Submitted At", _DONATIONS_HEADERS)
    don_data = []
    for idx, r in enumerate(d_rows[d_hdr_row:], start=d_hdr_row + 1):
        if not any(str(c).strip() for c in r):
            continue
        rec = _row_to_donation_dict(d_headers, r, row_num=idx)
        don_data.append([str(rec.get(h, "")) for h in _DONATIONS_HEADERS])
    _write_decorated_tab(
        ss, _DONATIONS_SHEET,
        "📊 All-Time Donation Ledger — Donations (Start to End)",
        _donation_summary_rows(11),
        _DONATIONS_HEADERS, don_data,
        theme=_THEME_EMERALD, status_col_idx=14, currency_cols=(4, 5, 15), plain_text_cols=(7, 8, 9), min_rows=1000,
    )
    _donations_header_checked = True
    decorated.append(_DONATIONS_SHEET)

    # 2. All Monthly Tabs ("YYYY Month")
    for res in sync_all_monthly_sheets():
        if "tab_title" in res:
            decorated.append(res["tab_title"])

    # 3. Admins Tab (header row 7, data row 8+)
    ws_adm = _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
    adm_recs = _table_records(ws_adm, "Admin User ID", _ADMINS_HEADERS)
    adm_data = [[str(r.get(h, "")) for h in _ADMINS_HEADERS] for r in adm_recs]
    _write_decorated_tab(
        ss, _ADMINS_SHEET,
        "👨‍💼 Authorized Administrators Directory — Admins",
        [
            ["👨‍💼 Active Admins", '=COUNTIF(E8:E, "active")', "Admins", "100%", "Authorized to verify & broadcast"],
            ["⭐ Super Admins", '=COUNTIF(D8:D, "Super Admin")', "Admins", "", "ENV ADMIN_IDS"],
            ["📋 Total Listed Rows", '=COUNTA(A8:A)', "Rows", "", "Total entries in directory"],
        ],
        _ADMINS_HEADERS, adm_data,
        theme=_THEME_TEAL, status_col_idx=4, plain_text_cols=(0,),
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
        ss, _ACCOUNTS_SHEET,
        "💳 Class Payment Accounts Directory — Payment Accounts",
        [
            ["🏫 Active Classes Shown to Students", '=COUNTIF(H9:H, TRUE)', "Classes", '=COUNTA(A9:A)', "Classes listed in Student flow"],
            ["💙 KBZPay Configured", '=COUNTA(C9:C)', "Accounts", "", "Classes accepting KBZPay"],
            ["💜 WavePay Configured", '=COUNTA(E9:E)', "Accounts", "", "Classes accepting WavePay"],
            ["🟡 NUGPay Configured", '=COUNTA(G9:G)', "Accounts", "", "Classes accepting NUGPay"],
        ],
        _ACCOUNTS_HEADERS, acc_data,
        theme=_THEME_NAVY, status_col_idx=7, plain_text_cols=(2, 4, 6),
    )
    decorated.append(_ACCOUNTS_SHEET)

    # 5. Users Tab (header row 6, data row 7+)
    ws_usr = _ensure_tab(_USERS_SHEET, _USERS_HEADERS)
    usr_recs = _table_records(ws_usr, "User ID", _USERS_HEADERS)
    usr_data = [[str(r.get(h, "")) for h in _USERS_HEADERS] for r in usr_recs]
    _write_decorated_tab(
        ss, _USERS_SHEET,
        "👥 Registered Bot Users & Sessions — Users",
        [
            ["👥 Total Registered Users", '=COUNTA(A7:A)', "Users", "", "Available for DM broadcast"],
            ["🔄 Active Donation Sessions", '=COUNTA(D7:D)', "Sessions", "", "Live step state backup"],
        ],
        _USERS_HEADERS, usr_data,
        theme=_THEME_TEAL, plain_text_cols=(0,),
    )
    decorated.append(_USERS_SHEET)

    # 6. Monitored Chats Tab (header row 8, data row 9+)
    ws_ch = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
    ch_recs = _table_records(ws_ch, "Chat ID", _CHATS_HEADERS)
    ch_data = [[str(r.get(h, "")) for h in _CHATS_HEADERS] for r in ch_recs]
    _write_decorated_tab(
        ss, _CHATS_SHEET,
        "🛡️ Protected K-12 Groups & Channels — Monitored Chats",
        [
            ["🛡️ Active Protected Chats", '=COUNTIF(D9:D, "active")', "Chats", '=COUNTA(A9:A)', "K-12 protection enabled"],
            ["📚 Grade Level (Primary/Middle/High)", '=COUNTIF(F9:F, "Primary")+COUNTIF(F9:F, "Middle")+COUNTIF(F9:F, "High")', "Chats", "", "Grade-targeted groups/channels"],
            ["🏫 Schoolwide Chats", '=COUNTIF(F9:F, "Schoolwide")', "Chats", "", "Schoolwide announcements"],
            ["👩‍🏫 Teachers Chats", '=COUNTIF(F9:F, "Teachers")', "Chats", "", "Teacher groups/channels"],
        ],
        _CHATS_HEADERS, ch_data,
        theme=_THEME_NAVY, status_col_idx=3, plain_text_cols=(0,),
    )
    decorated.append(_CHATS_SHEET)

    # 7. Moderation Settings Tab (header row 6, data row 7+)
    ws_ms = _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
    ms_recs = _table_records(ws_ms, "Chat ID", _MOD_SETTINGS_HEADERS)
    ms_data = [[str(r.get(h, "")) for h in _MOD_SETTINGS_HEADERS] for r in ms_recs]
    _write_decorated_tab(
        ss, _MOD_SETTINGS_SHEET,
        "⚙️ K-12 Safety Policy Overrides — Moderation Settings",
        [
            ["⚙️ Configured Rule Rows", '=COUNTA(A7:A)', "Rules", "", "GLOBAL or per-chat policies"],
            ["📄 Homework Mode Enabled", '=COUNTIF(I7:I, TRUE)', "Active", "", "Allows clean homework PDFs & photos"],
        ],
        _MOD_SETTINGS_HEADERS, ms_data,
        theme=_THEME_NAVY,
    )
    decorated.append(_MOD_SETTINGS_SHEET)

    # 8. Moderation Logs Tab (header row 8, data row 9+)
    ws_ml = _ensure_tab(_MOD_LOGS_SHEET, _MOD_LOGS_HEADERS)
    ml_recs = _table_records(ws_ml, "Timestamp", _MOD_LOGS_HEADERS)
    ml_data = [[str(r.get(h, "")) for h in _MOD_LOGS_HEADERS] for r in ml_recs]
    _write_decorated_tab(
        ss, _MOD_LOGS_SHEET,
        "📜 K-12 Security Audit Trail — Moderation Logs",
        [
            ["📜 Total Logged Violations", '=COUNTA(A9:A)', "Events", "", "All blocked/muted incidents"],
            ["🔗 Non-Admin Links Blocked", '=COUNTIF(F9:F, "link")', "Events", "", "Unauthorized URLs removed"],
            ["🤬 Harassment / Slurs Blocked", '=COUNTIF(F9:F, "harassment")', "Events", "", "EN + MM toxic messages removed"],
            ["🔞 NSFW Media Blocked", '=COUNTIF(F9:F, "nsfw_media")', "Events", "", "Explicit media removed"],
        ],
        _MOD_LOGS_HEADERS, ml_data,
        theme=_THEME_NAVY, plain_text_cols=(1, 3),
    )
    decorated.append(_MOD_LOGS_SHEET)

    # 9. Settings Tab (header row 6, data row 7+)
    ws_set = _ensure_tab(_SETTINGS_SHEET, _SETTINGS_HEADERS)
    set_recs = _table_records(ws_set, "Key", _SETTINGS_HEADERS)
    set_data = [[str(r.get(h, "")) for h in _SETTINGS_HEADERS] for r in set_recs]
    _write_decorated_tab(
        ss, _SETTINGS_SHEET,
        "🔧 Bot Messages & Custom Keywords — Settings",
        [
            ["🔧 Total Setting Keys", '=COUNTA(A7:A)', "Keys", "", "Runtime bot configuration"],
            ["🚫 Banned Keywords Status", '=IF(COUNTIF(A7:A, "mod_banned_words")>0, "Configured", "Default")', "Status", "", "Custom moderation keywords"],
        ],
        _SETTINGS_HEADERS, set_data,
        theme=_THEME_TEAL,
    )
    decorated.append(_SETTINGS_SHEET)

    return decorated


def sync_month_sheet(year: int | None = None, month: int | None = None) -> dict:
    """
    Create/update the monthly worksheet (e.g. '2026 December') with:
      - Monthly Total, KBZPay Total, WavePay Total, NUGPay Total (live formulas + counts)
      - Pending & Rejected summary rows
      - Unified decorated header & zebra styling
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
        hdr_row, headers, all_rows = _read_table(ws_don, "Submitted At", _DONATIONS_HEADERS)

        month_records: list[dict] = []
        month_data_rows: list[list[str]] = []
        for idx, raw_row in enumerate(all_rows[hdr_row:], start=hdr_row + 1):
            if not any(str(c).strip() for c in raw_row):
                continue
            rec = _row_to_donation_dict(headers, raw_row, row_num=idx)
            ym = _parse_donation_year_month(rec.get("Submitted At", ""))
            if ym != (y, m):
                continue
            month_records.append(rec)
            month_data_rows.append([str(rec.get(h, "")) for h in _DONATIONS_HEADERS])

        summary = _compute_monthly_summary_from_records(month_records)
        created, _ = _write_decorated_tab(
            ss=ss,
            tab_title=tab_title,
            banner_title=f"📊 Monthly Donation Report — {tab_title}",
            summary_rows=_donation_summary_rows(11),
            headers=_DONATIONS_HEADERS,
            data_rows=month_data_rows,
            theme=_THEME_EMERALD,
            status_col_idx=14,
            currency_cols=(4, 5, 15),
            plain_text_cols=(7, 8, 9),
            min_rows=200,
        )
        _ensured_month_tabs.add(tab_title)

        summary.update({"tab_title": tab_title, "month": prefix, "created": created, "row_count": len(month_data_rows)})
        return summary
    except Exception as e:
        print(f"[sheets] sync_month_sheet({tab_title}) failed: {e}")
        return {"tab_title": tab_title, "month": prefix, "error": str(e)}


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
        ws.append_row([uid_str, username, first_seen, ""], value_input_option="USER_ENTERED")
    except Exception as e:
        print(f"[sheets] register_user failed: {e}")


def get_all_user_ids() -> list[int]:
    """Returns all registered user IDs for broadcast."""
    try:
        ws = get_sheet(_USERS_SHEET)
        hdr_row, _, rows = _read_table(ws, "User ID", _USERS_HEADERS)
        return [int(str(r[0]).strip()) for r in rows[hdr_row:] if r and str(r[0]).strip().isdigit()]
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

        payload = "" if (step == "idle" and not data) else json.dumps({"step": step, "data": data, "ts": int(time.time())}, ensure_ascii=False)
        uid_str = str(user_id).strip()
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and str(row[0]).strip() == uid_str:
                ws.update_cell(idx, 4, payload)
                return True
        if payload:
            first_seen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            ws.append_row([uid_str, uid_str, first_seen, payload], value_input_option="USER_ENTERED")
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
            if row and str(row[0]).strip() == uid_str and len(row) > 3 and str(row[3]).strip():
                obj = json.loads(str(row[3]).strip())
                if time.time() - int(obj.get("ts", 0)) <= max_age_seconds:
                    return {"step": str(obj.get("step", "idle")), "data": dict(obj.get("data", {}))}
                return None
    except Exception:
        pass
    return None


# ─── Certificate helpers ──────────────────────────────────────────────────────

def get_latest_donation_by_user(user_id: int, confirmed_only: bool = False) -> dict | None:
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
            if confirmed_only and str(rec.get("Status", "")).strip().lower() != "confirmed":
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
    if cached and cached[:3] == (clean_title, chat_type, status) and (category is None or cached[3] == category):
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
                ws.update(values=[[cid, clean_title, chat_type, status, now_str, final_cat]], range_name=f"A{idx}:F{idx}")
                _known_chats_cache[cid] = (clean_title, chat_type, status, final_cat)
                return
        final_cat = category or ""
        ws.append_row([cid, clean_title, chat_type, status, now_str, final_cat], value_input_option="USER_ENTERED")
        _known_chats_cache[cid] = (clean_title, chat_type, status, final_cat)
    except Exception as e:
        print(f"[sheets] register_monitored_chat failed: {e}")


def set_chat_category(chat_id: int | str, category: str) -> bool:
    """Assign a broadcast/school category (Primary, Middle, High, Schoolwide, Teachers) to a chat."""
    cid = str(chat_id)
    cat = category.strip()
    try:
        ws = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
        _ensure_chats_category_header(ws)
        hdr_row, _, rows = _read_table(ws, "Chat ID", _CHATS_HEADERS)
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[hdr_row:], start=hdr_row + 1):
            if row and row[0].strip() == cid:
                title = row[1] if len(row) > 1 else cid
                ctype = row[2] if len(row) > 2 else "group"
                status = row[3] if len(row) > 3 else "active"
                ws.update(values=[[cid, title, ctype, status, now_str, cat]], range_name=f"A{idx}:F{idx}")
                _known_chats_cache[cid] = (title, ctype, status, cat)
                return True
        ws.append_row([cid, f"Chat {cid}", "group", "active", now_str, cat], value_input_option="USER_ENTERED")
        _known_chats_cache[cid] = (f"Chat {cid}", "group", "active", cat)
        return True
    except Exception as e:
        print(f"[sheets] set_chat_category failed: {e}")
        return False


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
            records = [r for r in records if str(r.get("Status", "active")).strip().lower() == "active"]
        return records
    except Exception as e:
        print(f"[sheets] get_monitored_chats failed: {e}")
        return [
            {"Chat ID": cid, "Title": item[0], "Type": item[1], "Status": item[2], "Updated At": "", "Category": item[3] if len(item) > 3 else ""}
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
            cfg["links_admin_only"] = _parse_bool(row.get("Links Admin Only"), cfg["links_admin_only"])
            cfg["harassment_proof"] = _parse_bool(row.get("Harassment Proof"), cfg["harassment_proof"])
            cfg["nude_proof"] = _parse_bool(row.get("Nude Proof"), cfg["nude_proof"])
            cfg["media_lock"] = _parse_bool(row.get("Media Lock"), cfg["media_lock"])
            cfg["auto_mute_strikes"] = _parse_int(row.get("Auto Mute Strikes"), cfg["auto_mute_strikes"])
            cfg["warn_in_chat"] = _parse_bool(row.get("Warn In Chat"), cfg["warn_in_chat"])
            cfg["homework_mode"] = _parse_bool(row.get("Homework Mode"), cfg["homework_mode"])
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
        ws.append_row([
            ts,
            str(chat_id),
            chat_title or str(chat_id),
            str(user_id or ""),
            username or "",
            category,
            action,
            reason[:150],
            safe_snippet,
        ], value_input_option="USER_ENTERED")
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

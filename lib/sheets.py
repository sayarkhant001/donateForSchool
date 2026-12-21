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


def setup_sheets():
    """Ensure all required tabs, upgraded headers, Admins tab, and current monthly sheet exist."""
    ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
    _ensure_donations_n_header(ws_don)

    _ensure_tab(_ADMINS_SHEET, _ADMINS_HEADERS)
    _ensure_tab(_ACCOUNTS_SHEET, _ACCOUNTS_HEADERS)
    _ensure_tab(_SETTINGS_SHEET, ["Key", "Value"])
    _ensure_tab(_USERS_SHEET, ["User ID", "Username", "First Seen"])
    ws_chats = _ensure_tab(_CHATS_SHEET, _CHATS_HEADERS)
    try:
        c_hdr = ws_chats.row_values(1)
        if len(c_hdr) == 5:
            if getattr(ws_chats, "col_count", 6) < 6:
                ws_chats.add_cols(6 - ws_chats.col_count)
            ws_chats.update_cell(1, 6, "Category")
    except Exception as e:
        print(f"[sheets] Monitored Chats header check skipped: {e}")
    ws_mod = _ensure_tab(_MOD_SETTINGS_SHEET, _MOD_SETTINGS_HEADERS)
    try:
        m_hdr = ws_mod.row_values(1)
        if len(m_hdr) == 8:
            if getattr(ws_mod, "col_count", 9) < 9:
                ws_mod.add_cols(9 - ws_mod.col_count)
            ws_mod.update_cell(1, 9, "Homework Mode")
    except Exception as e:
        print(f"[sheets] Moderation Settings header check skipped: {e}")
    _ensure_tab(_MOD_LOGS_SHEET, [
        "Timestamp", "Chat ID", "Chat Title", "User ID",
        "Username", "Category", "Action", "Reason", "Snippet",
    ])
    try:
        seed_env_admins()
    except Exception as e:
        print(f"[sheets] seed_env_admins skipped: {e}")
    try:
        sync_all_monthly_sheets()
    except Exception as e:
        print(f"[sheets] sync_all_monthly_sheets skipped: {e}")


def _col_letter(n: int) -> str:
    """Convert 1-based column index to Excel/Sheets column letters (1->A, 18->R)."""
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _ensure_donations_n_header(ws: gspread.Worksheet):
    """Upgrade legacy 13-col or 14-col Donations headers to full 18-col A-R verification schema."""
    global _donations_header_checked
    if _donations_header_checked:
        return
    try:
        hdr = ws.row_values(1)
        target_len = len(_DONATIONS_HEADERS)
        if len(hdr) < target_len:
            if getattr(ws, "col_count", target_len) < target_len:
                ws.add_cols(target_len - ws.col_count)
            for idx in range(len(hdr) + 1, target_len + 1):
                ws.update_cell(1, idx, _DONATIONS_HEADERS[idx - 1])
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
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return False
        headers = [h.strip() for h in rows[0]]
        sid_idx = headers.index("Student ID") if "Student ID" in headers else 1
        tx_idx = headers.index("Transaction ID") if "Transaction ID" in headers else 9
        st_idx = headers.index("Status") if "Status" in headers else 14

        target_tx = transaction_id.strip()
        target_sid = student_id.strip()
        for row in rows[1:]:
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
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return []
        headers = [h.strip() for h in rows[0]]
        pending = []
        for idx, row in enumerate(rows[1:], start=2):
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
    """Return single Donations record for 1-based sheet row_num (>= 2), or None."""
    if row_num < 2:
        return None
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        rows = ws.get_all_values()
        if row_num > len(rows):
            return None
        headers = [h.strip() for h in rows[0]]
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
        rows = ws.get_all_values()
        if row_num < 2 or row_num > len(rows):
            return None
        headers = [h.strip() for h in rows[0]]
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
        rows = ws.get_all_values()
        if row_num < 2 or row_num > len(rows):
            return None
        headers = [h.strip() for h in rows[0]]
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

def get_all_classes() -> list[str]:
    """Returns ordered list of classes from Payment Accounts sheet (one row per class)."""
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        records = ws.get_all_records()
        return [
            str(r.get("Class", "")).strip()
            for r in records
            if str(r.get("Class", "")).strip()
        ]
    except Exception as e:
        print(f"[sheets] get_all_classes failed: {e}")
        return []


def _row_for_class(class_name: str) -> dict | None:
    """Return the single sheet row dict for a given class, or None."""
    try:
        ws = get_sheet(_ACCOUNTS_SHEET)
        records = ws.get_all_records()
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
        return ws.get_all_records()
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
        records = ws.get_all_records()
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
        ws = _ensure_tab(_SETTINGS_SHEET, ["Key", "Value"])
        rows = ws.get_all_values()
        for idx, row in enumerate(rows[1:], start=2):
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
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return base
        headers = [h.strip() for h in rows[0]]

        for idx, r in enumerate(rows[1:], start=2):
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
        rows = ws.get_all_values()
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[1:], start=2):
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
        records = ws.get_all_records()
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
        for row in ws_u.get_all_values()[1:]:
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


def _format_monthly_worksheet(ss: gspread.Spreadsheet, ws: gspread.Worksheet):
    """Apply clean header/summary styling to a real Google Worksheet (best-effort)."""
    sheet_id = getattr(ws, "id", None)
    if sheet_id is None or not hasattr(ss, "batch_update"):
        return
    try:
        requests = [
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {"frozenRowCount": 10},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            },
            # Banner row 1
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 6},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.11, "green": 0.26, "blue": 0.20},
                            "textFormat": {"bold": True, "fontSize": 12, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            },
            # Summary header row 2 & data table header row 10
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 0, "endColumnIndex": 6},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.85, "green": 0.93, "blue": 0.89},
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            },
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 9, "endRowIndex": 10, "startColumnIndex": 0, "endColumnIndex": 18},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.13, "green": 0.35, "blue": 0.53},
                            "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            },
            # Highlight Monthly Total row 3
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 3, "startColumnIndex": 0, "endColumnIndex": 6},
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.92, "green": 0.97, "blue": 0.93},
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            },
            # Format Ks amounts in B3:B8
            {
                "repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 8, "startColumnIndex": 1, "endColumnIndex": 2},
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "NUMBER", "pattern": "#,##0"}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
        ]
        ss.batch_update({"requests": requests})
    except Exception as e:
        print(f"[sheets] _format_monthly_worksheet skipped: {e}")


def sync_month_sheet(year: int | None = None, month: int | None = None) -> dict:
    """
    Create/update the monthly worksheet (e.g. '2026 December') with:
      - Monthly Total, KBZPay Total, WavePay Total, NUGPay Total (live formulas + counts)
      - Pending & Rejected summary rows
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
        all_rows = ws_don.get_all_values()
        headers = [h.strip() for h in (all_rows[0] if all_rows else _DONATIONS_HEADERS)]

        month_records: list[dict] = []
        month_data_rows: list[list[str]] = []
        for idx, raw_row in enumerate(all_rows[1:], start=2):
            if not any(str(c).strip() for c in raw_row):
                continue
            rec = _row_to_donation_dict(headers, raw_row, row_num=idx)
            ym = _parse_donation_year_month(rec.get("Submitted At", ""))
            if ym != (y, m):
                continue
            month_records.append(rec)
            month_data_rows.append([str(rec.get(h, "")) for h in _DONATIONS_HEADERS])

        summary = _compute_monthly_summary_from_records(month_records)
        updated_str = now.strftime("%Y-%m-%d %I:%M:%S %p MMT")

        sheet_grid: list[list[str]] = [
            [f"📊 Monthly Donation Report — {tab_title}", "Time Zone: MMT (UTC+6:30)", "", "Last Synced", updated_str],
            ["Summary Category", "Total Amount (Ks)", "Unit", "Donations Count", "Description"],
            ["💰 Monthly Total (Confirmed)", '=SUMIFS(P11:P, O11:O, "Confirmed")', "Ks", '=COUNTIF(O11:O, "Confirmed")', "Confirmed donations total"],
            ["💙 KBZPay Total (Confirmed)", '=SUMIFS(P11:P, D11:D, "KBZ*", O11:O, "Confirmed")', "Ks", '=COUNTIFS(D11:D, "KBZ*", O11:O, "Confirmed")', "KBZPay confirmed total"],
            ["💜 WavePay Total (Confirmed)", '=SUMIFS(P11:P, D11:D, "Wave*", O11:O, "Confirmed")', "Ks", '=COUNTIFS(D11:D, "Wave*", O11:O, "Confirmed")', "WavePay confirmed total"],
            ["🟡 NUGPay Total (Confirmed)", '=SUMIFS(P11:P, D11:D, "NUG*", O11:O, "Confirmed")', "Ks", '=COUNTIFS(D11:D, "NUG*", O11:O, "Confirmed")', "NUGPay confirmed total"],
            ["⏳ Pending Verification", '=SUMIFS(E11:E, O11:O, "Pending")', "Ks", '=COUNTIF(O11:O, "Pending")', "Awaiting admin approval"],
            ["❌ Rejected", '=SUMIFS(E11:E, O11:O, "Rejected")', "Ks", '=COUNTIF(O11:O, "Rejected")', "Rejected submissions"],
            [""],
            list(_DONATIONS_HEADERS),
        ] + month_data_rows

        created = False
        try:
            ws_m = ss.worksheet(tab_title)
        except gspread.WorksheetNotFound:
            ws_m = ss.add_worksheet(title=tab_title, rows=max(200, len(sheet_grid) + 50), cols=len(_DONATIONS_HEADERS))
            created = True

        if getattr(ws_m, "col_count", len(_DONATIONS_HEADERS)) < len(_DONATIONS_HEADERS):
            ws_m.add_cols(len(_DONATIONS_HEADERS) - ws_m.col_count)

        if hasattr(ws_m, "clear"):
            ws_m.clear()
        end_col = _col_letter(len(_DONATIONS_HEADERS))
        ws_m.update(
            values=sheet_grid,
            range_name=f"A1:{end_col}{len(sheet_grid)}",
            value_input_option="USER_ENTERED",
        )
        _format_monthly_worksheet(ss, ws_m)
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
        for row in ws_don.get_all_values()[1:]:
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


# ─── Users (for broadcast) ────────────────────────────────────────────────────

def register_user(user_id: int, username: str):
    """Add user to Users tab if not already present."""
    try:
        ws = get_sheet(_USERS_SHEET)
        ids = ws.col_values(1)[1:]  # skip header
        if str(user_id) not in ids:
            first_seen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            ws.append_row([str(user_id), username, first_seen],
                          value_input_option="USER_ENTERED")
    except Exception as e:
        print(f"[sheets] register_user failed: {e}")


def get_all_user_ids() -> list[int]:
    """Returns all registered user IDs for broadcast."""
    try:
        ws = get_sheet(_USERS_SHEET)
        ids = ws.col_values(1)[1:]  # skip header
        return [int(i) for i in ids if i.isdigit()]
    except Exception as e:
        print(f"[sheets] get_all_user_ids failed: {e}")
        return []


# ─── Certificate helpers ──────────────────────────────────────────────────────

def get_latest_donation_by_user(user_id: int, confirmed_only: bool = False) -> dict | None:
    """
    Return the most recent Donations row for the given Telegram user_id,
    or None if not found. When confirmed_only=True, only Confirmed rows qualify.
    """
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return None
        headers = [h.strip() for h in rows[0]]
        target_uid = str(user_id).strip()

        matched_rec = None
        for idx, row in enumerate(rows[1:], start=2):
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
        if getattr(ws, "col_count", 6) < 6:
            ws.add_cols(6 - ws.col_count)
        if len(ws.row_values(1)) == 5:
            ws.update_cell(1, 6, "Category")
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
        rows = ws.get_all_values()
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[1:], start=2):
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
        rows = ws.get_all_values()
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[1:], start=2):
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
        rows = ws.get_all_values()
        now_str = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")
        for idx, row in enumerate(rows[1:], start=2):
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
        records = ws.get_all_records()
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
        records = ws.get_all_records()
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
        if getattr(ws, "col_count", 9) < 9:
            ws.add_cols(9 - ws.col_count)
        if len(ws.row_values(1)) == 8:
            ws.update_cell(1, 9, "Homework Mode")
        rows = ws.get_all_values()
        updated = False
        for idx, row in enumerate(rows[1:], start=2):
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
        ws = _ensure_tab(_MOD_LOGS_SHEET, [
            "Timestamp", "Chat ID", "Chat Title", "User ID",
            "Username", "Category", "Action", "Reason", "Snippet",
        ])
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
        ws = _ensure_tab(_MOD_LOGS_SHEET, [
            "Timestamp", "Chat ID", "Chat Title", "User ID",
            "Username", "Category", "Action", "Reason", "Snippet",
        ])
        records = ws.get_all_records()
        return records[-limit:][::-1]
    except Exception as e:
        print(f"[sheets] get_recent_mod_logs failed: {e}")
        return []

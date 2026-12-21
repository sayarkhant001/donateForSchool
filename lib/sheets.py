"""
lib/sheets.py — Google Sheets integration for the school donation & safety bot.

Sheet Tabs:
  "Donations"           — one row per donation submission
  "Payment Accounts"    — class -> KBZ/Wave/NUG account mapping
  "Settings"            — configurable bot messages & banned words
  "Users"               — tracks all user IDs for broadcast
  "Monitored Chats"     — groups & channels protected by the K-12 guard
  "Moderation Settings" — per-chat / GLOBAL K-12 security policy overrides
  "Moderation Logs"     — audit trail of deleted links, harassment, NSFW media

Donations columns (A-N):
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
"""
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
_ACCOUNTS_SHEET     = "Payment Accounts"
_SETTINGS_SHEET     = "Settings"
_USERS_SHEET        = "Users"
_CHATS_SHEET        = "Monitored Chats"
_MOD_SETTINGS_SHEET = "Moderation Settings"
_MOD_LOGS_SHEET     = "Moderation Logs"

_SETTINGS_TTL = 120.0
_MOD_SETTINGS_TTL = 60.0

_client: gspread.Client | None = None
_spreadsheet: gspread.Spreadsheet | None = None
_settings_cache: dict | None = None
_settings_cache_ts: float = 0.0
_donations_header_checked: bool = False
_known_chats_cache: dict[str, tuple[str, str, str]] = {}
_mod_settings_cache: dict[str, tuple[float, dict]] = {}

_DONATIONS_HEADERS = [
    "Submitted At", "Student ID", "Class", "Payment Method",
    "Entered Amount (Ks)", "SS Amount (Ks)",
    "Transaction Date & Time", "From Account", "To Account",
    "Transaction ID", "Screenshot Link", "Submitted By", "Telegram User ID",
    "Amount Match",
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
    _settings_cache = None
    _settings_cache_ts = 0.0
    _donations_header_checked = False
    _known_chats_cache.clear()
    _mod_settings_cache.clear()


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
    """Ensure all required tabs and headers exist. Call once on deploy."""
    ws_don = _ensure_tab(_DONATIONS_SHEET, _DONATIONS_HEADERS)
    # Upgrade legacy 13-col Donations header cleanly by appending Amount Match in col 14
    try:
        hdr = ws_don.row_values(1)
        if len(hdr) == 13:
            if getattr(ws_don, "col_count", 14) < 14:
                ws_don.add_cols(14 - ws_don.col_count)
            ws_don.update_cell(1, 14, "Amount Match")
    except Exception as e:
        print(f"[sheets] Donations header check skipped: {e}")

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


def _ensure_donations_n_header(ws: gspread.Worksheet):
    global _donations_header_checked
    if _donations_header_checked:
        return
    try:
        hdr = ws.row_values(1)
        if len(hdr) == 13:
            if getattr(ws, "col_count", 14) < 14:
                ws.add_cols(14 - ws.col_count)
            ws.update_cell(1, 14, "Amount Match")
        _donations_header_checked = True
    except Exception:
        pass


# ─── Donations ────────────────────────────────────────────────────────────────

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
) -> bool:
    """Appends one donation row (14 columns A-N). Returns True on success."""
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        _ensure_donations_n_header(ws)
        submitted_at = _mmt_now().strftime("%Y-%m-%d %I:%M:%S %p MMT")

        match_msg = (
            "ပမာဏ ကိုက်ညီပါသည်။"
            if str(entered_amount).strip() == str(ss_amount).strip()
            else "ပမာဏ မကိုက်ညီသဖြင့် လူကိုယ်တိုင်စစ်ဆေးရန် လိုအပ်ပါသည်။"
        )

        row = [
            submitted_at,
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
        ]
        ws.append_row(row, value_input_option="USER_ENTERED")
        return True
    except Exception as e:
        print(f"[sheets] append_donation failed: {e}")
        return False


def is_duplicate_transaction(transaction_id: str, student_id: str) -> bool:
    """Returns True if this Transaction ID already exists for the SAME Student ID."""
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

        target_tx = transaction_id.strip()
        target_sid = student_id.strip()
        for row in rows[1:]:
            s_id = row[sid_idx].strip() if len(row) > sid_idx else ""
            t_id = row[tx_idx].strip() if len(row) > tx_idx else ""
            if t_id == target_tx and s_id == target_sid:
                return True
        return False
    except Exception as e:
        print(f"[sheets] is_duplicate_transaction failed: {e}")
        return False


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
    """Aggregate donation stats where Submitted At starts with prefix (MMT)."""
    base = {
        key_name: prefix,
        "total_count": 0,
        "total_entered_ks": 0,
        "by_class": {},
        "by_method": {"KBZ": 0, "Wave": 0, "NUG": 0},
    }
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return base
        headers = [h.strip() for h in rows[0]]
        idx_sub = headers.index("Submitted At") if "Submitted At" in headers else 0
        idx_cls = headers.index("Class") if "Class" in headers else 2
        idx_met = headers.index("Payment Method") if "Payment Method" in headers else 3
        idx_amt = headers.index("Entered Amount (Ks)") if "Entered Amount (Ks)" in headers else 4

        for r in rows[1:]:
            submitted = str(r[idx_sub] if len(r) > idx_sub else "")
            if not submitted.startswith(prefix):
                continue
            base["total_count"] += 1
            raw_amt = str(r[idx_amt] if len(r) > idx_amt else "0").replace(",", "")
            try:
                amt = int(float(raw_amt))
            except Exception:
                amt = 0
            base["total_entered_ks"] += amt
            cls = str(r[idx_cls] if len(r) > idx_cls else "Unknown").strip() or "Unknown"
            base["by_class"][cls] = base["by_class"].get(cls, 0) + amt
            m_key = _normalize_method_key(str(r[idx_met] if len(r) > idx_met else ""))
            base["by_method"][m_key] = base["by_method"].get(m_key, 0) + amt
        return base
    except Exception as e:
        print(f"[sheets] _aggregate_stats({prefix}) failed: {e}")
        return base


def get_daily_stats(date_str: str | None = None) -> dict:
    """
    Returns donation stats for a given date (YYYY-MM-DD in MMT).
    Returns: {date, total_count, total_entered_ks, by_class, by_method}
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

def get_latest_donation_by_user(user_id: int) -> dict | None:
    """
    Return the most recent Donations row for the given Telegram user_id,
    or None if the user has no donations.
    Handles both 13-column and 14-column Donations rows cleanly.
    """
    try:
        ws = get_sheet(_DONATIONS_SHEET)
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return None
        headers = [h.strip() for h in rows[0]]
        uid_idx = headers.index("Telegram User ID") if "Telegram User ID" in headers else 12
        target_uid = str(user_id).strip()

        matched_row = None
        for row in rows[1:]:
            val = row[uid_idx].strip() if len(row) > uid_idx else ""
            if val == target_uid:
                matched_row = row

        if matched_row is None:
            return None

        record = {}
        for i, h in enumerate(headers):
            record[h] = matched_row[i] if i < len(matched_row) else ""
        return record
    except Exception as e:
        print(f"[sheets] get_latest_donation_by_user failed: {e}")
        return None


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
                ws.update(f"A{idx}:F{idx}", [[cid, clean_title, chat_type, status, now_str, final_cat]])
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
                ws.update(f"A{idx}:F{idx}", [[cid, title, ctype, status, now_str, cat]])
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
                ws.update(f"A{idx}:I{idx}", [row_values])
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

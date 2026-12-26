"""
api/index.py — Vercel serverless entry point for the DonatingBot + K-12 School Guard.

Routes:
  POST /api/webhook  — Telegram webhook
  GET  /api/setup    — One-time sheet tab setup
  GET  /api/seed     — Seed default accounts/settings
  GET  /             — Health check
"""
import html
import io
import json
import os
import re
import time
import telebot
from http.server import BaseHTTPRequestHandler

from lib import broadcast, cert, config, moderation, phash, security, sheets, state, vision
from lib import messages as MSG
from lib.drive import upload_screenshot
from lib.vision import extract_payment_info

# ─── Bot instance ─────────────────────────────────────────────────────────────
bot = telebot.TeleBot(config.BOT_TOKEN, threaded=False)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _safe_delete(chat_id: int, message_id: int):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def _get_webapp_url(mode: str = "") -> str:
    """Return HTTPS Mini App URL (Telegram requires HTTPS for WebAppInfo buttons)."""
    base = (
        os.getenv("WEBAPP_URL", "").strip()
        or os.getenv("PUBLIC_BASE_URL", "").strip()
        or "https://donate-for-school.vercel.app"
    ).rstrip("/")
    if not base.startswith("https://"):
        base = "https://donate-for-school.vercel.app"
    return f"{base}/api/webapp?mode={mode}" if mode else f"{base}/api/webapp"


def _make_webapp_button(label: str, mode: str = "") -> telebot.types.InlineKeyboardButton:
    """Create an InlineKeyboardButton carrying WebAppInfo safely."""
    url = _get_webapp_url(mode)
    web_app_cls = getattr(telebot.types, "WebAppInfo", None)
    if web_app_cls is not None:
        return telebot.types.InlineKeyboardButton(label, web_app=web_app_cls(url))
    return telebot.types.InlineKeyboardButton(label, url=url)


def _safe_answer_callback(call_id: str, text: str | None = None):
    try:
        bot.answer_callback_query(call_id, text=text)
    except Exception:
        pass


def _normalize_student_id(raw: str) -> str:
    """Strip everything except letters and digits, uppercase."""
    return re.sub(r"[^A-Za-z0-9]", "", raw).upper()


def _display_name(user: telebot.types.User | None) -> str:
    if not user:
        return "Valued Donor"
    full = f"{getattr(user, 'first_name', '') or ''} {getattr(user, 'last_name', '') or ''}".strip()
    return full or getattr(user, "username", None) or str(user.id)


def _make_class_keyboard(classes: list[str]) -> telebot.types.InlineKeyboardMarkup:
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    buttons = [
        telebot.types.InlineKeyboardButton(f"📚 {c}", callback_data=f"class:{c}")
        for c in classes
    ]
    kb.add(*buttons)
    kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
    return kb


def _make_method_keyboard(methods: list[str]) -> telebot.types.InlineKeyboardMarkup:
    """Build method keyboard from whatever methods exist in the sheet for this class."""
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    buttons = [
        telebot.types.InlineKeyboardButton(
            _method_label(m), callback_data=f"method:{m}"
        )
        for m in methods
    ]
    kb.add(*buttons)
    kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
    return kb


def _method_label(method: str) -> str:
    """Return a brand-matched icon + label for any payment method."""
    m = (method or "").upper()
    if "WAVE" in m:
        return MSG.WAVE_LABEL
    if "NUG" in m:
        return MSG.NUG_LABEL
    if "KBZ" in m:
        return "🟦 KBZPay"
    if "CB" in m:
        return "🏦 CBPay"
    if "AYA" in m:
        return "🏦 AYAPay"
    return f"💳 {method}"


_LOGO_ASSETS = {
    "kbz": ("kbzpay.png", "kbzpay_card.png"),
    "wave": ("wavepay.png", "wavepay_card.png"),
    "nug": ("nugpay.png", "nugpay_card.png"),
    "banner": ("methods_banner.png", "methods_banner.png"),
}

_PHOTO_FILE_ID_CACHE: dict[tuple[str, bool], str] = {}

_USER_BOT_COMMANDS = [
    ("start", "🚀 စတင်လှူဒါန်းရန် / Welcome"),
    ("donate", "💰 လှူဒါန်းမှု စတင်မည်"),
    ("certificate", "🎓 ဂုဏ်ပြုလက်မှတ် ထုတ်ယူမည်"),
    ("cancel", "❌ လုပ်ဆောင်ချက် ပယ်ဖျက်မည်"),
]

_ADMIN_BOT_COMMANDS = _USER_BOT_COMMANDS + [
    ("admin", "👨‍💼 Admin / Finance ထိန်းချုပ်ခန်းမ"),
    ("broadcast", "📢 Broadcast ပို့မည်"),
    ("refresh", "⚡ Cache ချက်ချင်း Refresh"),
    ("unmute", "🔊 Group Mute ဖြုတ်ပေးမည်"),
]


def _resolve_logo_path(method_or_key: str, card: bool = False) -> str | None:
    """Resolve absolute filesystem path to a bundled official KBZPay/WavePay/NUGPay/banner PNG logo."""
    m = (method_or_key or "").strip().lower().replace(".png", "")
    key = None
    if "banner" in m or "all" in m:
        key = "banner"
    elif "kbz" in m:
        key = "kbz"
    elif "wave" in m:
        key = "wave"
    elif "nug" in m:
        key = "nug"
    if not key:
        return None
    fname = _LOGO_ASSETS[key][1 if card else 0]
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base_dir, "lib", "logos", fname)
    return p if os.path.isfile(p) else None


def _send_logo_photo(
    chat_id: int,
    method_or_key: str,
    caption: str,
    reply_markup=None,
    parse_mode: str | None = None,
    card: bool = True,
) -> bool:
    """
    Send a real official PNG logo in milliseconds using Telegram's cached file_id when warm,
    uploading cleanly from disk on cold start and caching the returned file_id.
    """
    logo_path = _resolve_logo_path(method_or_key, card=card)
    if not logo_path:
        return False

    cache_key = (os.path.basename(logo_path), bool(card))
    cached_fid = _PHOTO_FILE_ID_CACHE.get(cache_key)
    kwargs: dict = {"caption": caption, "reply_markup": reply_markup}
    if parse_mode:
        kwargs["parse_mode"] = parse_mode

    if cached_fid:
        try:
            bot.send_photo(chat_id, cached_fid, **kwargs)
            return True
        except Exception:
            _PHOTO_FILE_ID_CACHE.pop(cache_key, None)

    try:
        with open(logo_path, "rb") as fh:
            resp = bot.send_photo(chat_id, fh, **kwargs)
        photos = getattr(resp, "photo", None)
        if isinstance(photos, (list, tuple)) and photos:
            fid = getattr(photos[-1], "file_id", None)
            if isinstance(fid, str) and fid:
                _PHOTO_FILE_ID_CACHE[cache_key] = fid
        return True
    except Exception as e:
        print(f"[logo] send_photo({method_or_key}) failed: {e}")
        return False


def _sync_bot_commands(bot_inst: telebot.TeleBot | None = None) -> int:
    """Register Telegram '/' commands for students and scoped admins immediately."""
    b = bot_inst or bot
    count = 0
    try:
        user_cmds = [telebot.types.BotCommand(c, d) for c, d in _USER_BOT_COMMANDS]
        b.set_my_commands(user_cmds)
        count = len(user_cmds)

        admin_cmds = [telebot.types.BotCommand(c, d) for c, d in _ADMIN_BOT_COMMANDS]
        admin_ids: set[int] = set(config.ADMIN_IDS)
        try:
            for r in sheets.get_admins(active_only=True):
                uid_s = str(r.get("Admin User ID", "")).strip()
                if uid_s.isdigit():
                    admin_ids.add(int(uid_s))
        except Exception:
            pass
        scope_cls = getattr(telebot.types, "BotCommandScopeChat", None)
        if scope_cls is not None:
            for adm_id in sorted(admin_ids):
                try:
                    b.set_my_commands(admin_cmds, scope=scope_cls(adm_id))
                    count = max(count, len(admin_cmds))
                except Exception:
                    pass
    except Exception as e:
        print(f"[commands] _sync_bot_commands skipped: {e}")
    return count


def _perform_millisecond_refresh(
    sync_commands: bool = True,
    reload_sheets: bool = True,
) -> dict:
    """Clear all local caches in sub-millisecond time and immediately reload live accounts & commands."""
    t0 = time.perf_counter()
    sheets.clear_caches()
    security.clear_security_caches()
    cache_clear_ms = round((time.perf_counter() - t0) * 1000, 3)

    res: dict = {"cache_clear_ms": cache_clear_ms}
    if reload_sheets:
        res.update(sheets.refresh_live_caches(force_reload=True))
    if sync_commands:
        res["commands_synced"] = _sync_bot_commands(bot)
    res["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return res


def _make_start_keyboard(user_id: int | None = None) -> telebot.types.InlineKeyboardMarkup:
    """Inline action buttons attached directly to the welcome message (no bottom reply keyboard)."""
    kb = telebot.types.InlineKeyboardMarkup()
    kb.row(
        telebot.types.InlineKeyboardButton(MSG.START_BUTTON, callback_data="begin"),
        telebot.types.InlineKeyboardButton(MSG.CERT_BUTTON, callback_data="cert_menu"),
    )
    kb.row(
        _make_webapp_button("📱 မှတ်တမ်း · လက်မှတ် · Progress"),
    )
    if user_id is not None and security.is_admin(user_id):
        kb.row(
            telebot.types.InlineKeyboardButton(
                "👨‍💼 Admin ထိန်းချုပ်ခန်းမ",
                callback_data="adm_home_open",
            ),
            _make_webapp_button("📱 Admin WebApp", mode="admin"),
        )
    return kb


def _make_certificate_keyboard() -> telebot.types.InlineKeyboardMarkup:
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton(MSG.CERT_BUTTON, callback_data="get_cert"),
        telebot.types.InlineKeyboardButton(MSG.CERT_CUSTOM_NAME_BUTTON, callback_data="get_cert_custom"),
    )
    return kb


def _send_welcome(bot_inst: telebot.TeleBot, chat_id: int, user_id: int, username: str):
    """Clear any cached bottom reply keyboard and show polite welcome message with inline buttons."""
    sheets.register_user(user_id, username)
    welcome = sheets.get_setting("welcome_message", MSG.DEFAULT_WELCOME)
    bot_inst.send_message(
        chat_id,
        "မင်္ဂလာပါ 🙏✨",
        reply_markup=telebot.types.ReplyKeyboardRemove(),
    )
    bot_inst.send_message(
        chat_id,
        welcome,
        parse_mode="HTML",
        reply_markup=_make_start_keyboard(user_id),
    )
    state.set_step(user_id, "idle")


def _format_amount_safe(raw) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return f"{int(digits):,}" if digits else "0"


def _format_isolated_accounts_lines(
    accounts: list[dict],
    include_zero: bool = False,
    indent: str = "  ",
) -> list[str]:
    """Group accounts cleanly by provider (KBZ / Wave / NUG), showing per-account totals, provider subtotals, and final audit totals."""
    grouped: dict[str, list[dict]] = {"KBZ": [], "Wave": [], "NUG": [], "Other": []}
    for a in accounts:
        mk = a.get("method", "Other")
        key = mk if mk in ("KBZ", "Wave", "NUG") else "Other"
        if include_zero or a.get("confirmed_ks") or a.get("pending_ks"):
            grouped[key].append(a)

    meta = {
        "KBZ": ("🟦", "KBZPay"),
        "Wave": ("🟨", "WavePay"),
        "NUG": ("🔷", "NUGPay"),
        "Other": ("💳", "Other"),
    }
    out: list[str] = []
    provider_sums: list[tuple[str, str, int, int]] = []
    for mk in ("KBZ", "Wave", "NUG", "Other"):
        grp = grouped[mk]
        if not grp:
            continue
        icon, disp = meta[mk]
        out.append(f"{indent}{icon} <b>{disp} Accounts (Isolated)</b>")
        sum_ks = 0
        sum_cnt = 0
        for a in grp:
            holder = html.escape(str(a.get("account_name") or ""))
            num = html.escape(str(a.get("account_number") or "-"))
            lbl = f"{holder} (<code>{num}</code>)" if holder and holder != "-" else f"<code>{num}</code>"
            c_ks = int(a.get("confirmed_ks", 0) or 0)
            c_cnt = int(a.get("confirmed_count", 0) or 0)
            p_ks = int(a.get("pending_ks", 0) or 0)
            sum_ks += c_ks
            sum_cnt += c_cnt
            pend_note = f" [⏳ {p_ks:,} Ks]" if p_ks else ""
            out.append(f"{indent}  ◦ {lbl}: <b>{c_ks:,} Ks</b> ({c_cnt} ကြိမ်){pend_note}")
        out.append(f"{indent}  ➤ <b>All {disp} Sum: {sum_ks:,} Ks</b> ({sum_cnt} ကြိမ်)")
        provider_sums.append((icon, disp, sum_ks, sum_cnt))

    if provider_sums:
        grand_ks = sum(x[2] for x in provider_sums)
        grand_cnt = sum(x[3] for x in provider_sums)
        out.append(f"{indent}🧾 <b>Final Totals (Audit Summary)</b>")
        for icon, disp, s_ks, _ in provider_sums:
            out.append(f"{indent}  • {icon} All {disp}: <b>{s_ks:,} Ks</b>")
        out.append(f"{indent}  • 💰 <b>FINAL GRAND TOTAL: {grand_ks:,} Ks</b> ({grand_cnt} ကြိမ်)")
    return out


def _format_stats_message(s: dict, label: str) -> str:
    by_method = s.get("by_method", {})
    lines = [
        f"📑 <b>{label}</b>",
        "─────────────────────",
        f"✅ အတည်ပြုပြီး အကြိမ်ရေ - {s['total_count']} ကြိမ်",
        f"💰 အတည်ပြုပြီး စုစုပေါင်း - {s['total_entered_ks']:,} Ks",
        "",
        f"<b>🟦 KBZPay</b>  - {by_method.get('KBZ', 0):,} Ks",
        f"<b>🟨 WavePay</b> - {by_method.get('Wave', 0):,} Ks",
        f"<b>🔷 NUGPay</b>  - {by_method.get('NUG', 0):,} Ks",
    ]
    for extra_m, extra_amt in sorted(by_method.items()):
        if extra_m not in ("KBZ", "Wave", "NUG") and extra_amt:
            lines.append(f"<b>💳 {html.escape(str(extra_m))}</b> - {extra_amt:,} Ks")

    if s.get("pending_count"):
        lines.append(
            f"\n⏳ စိစစ်ရန် ကျန်ရှိ (Pending) - {s['pending_count']} ခု ({s.get('pending_ks', 0):,} Ks)"
        )

    if s.get("by_account"):
        acct_lines = _format_isolated_accounts_lines(s["by_account"], include_zero=False)
        if acct_lines:
            lines.append("\n<b>🏦 အကောင့်အလိုက် လက်ခံရရှိငွေ (Isolated by Provider)</b>")
            lines.extend(acct_lines)

    if s.get("by_class"):
        lines.append("\n<b>📚 တန်းအလိုက်</b>")
        for cls, amt in sorted(s["by_class"].items()):
            lines.append(f"  • {html.escape(str(cls))} - {amt:,} Ks")
    return "\n".join(lines)


def _accounts_match(expected: str, extracted: dict) -> bool:
    """
    Verify that the expected recipient account matches OCR extracted accounts.
    Returns True if no expected/found account can be compared, or if a match is found.
    """
    if not expected:
        return True
    norm_expected = re.sub(r"[^a-z0-9]", "", expected.lower())
    if not norm_expected:
        return True

    candidates = []
    if extracted.get("to_account"):
        candidates.append(extracted["to_account"])
    for c in extracted.get("found_accounts", []):
        if c not in candidates:
            candidates.append(c)

    if not candidates:
        return True  # OCR couldn't read any account number -> allow manual review

    for cand in candidates:
        norm_cand = re.sub(r"[^a-z0-9]", "", str(cand).lower())
        if not norm_cand:
            continue
        if norm_expected in norm_cand or norm_cand in norm_expected:
            return True
        # Handle masked phone numbers like 09****7735 -> compare trailing 4 digits
        if "*" in str(cand) and len(norm_cand) >= 4 and norm_expected.endswith(norm_cand[-4:]):
            return True
    return False


def _check_user_certificate_eligibility(user_id: int) -> tuple[dict | None, str | None]:
    """
    Only Admin-confirmed donations are eligible for a certificate.
    Returns (confirmed_donation, None) if eligible, else (None, polite_reason_message).
    """
    confirmed = sheets.get_latest_confirmed_donation_by_user(user_id)
    if confirmed:
        return confirmed, None

    latest = sheets.get_latest_donation_by_user(user_id, confirmed_only=False)
    if latest:
        st = str(latest.get("Status", "")).strip().lower()
        if st == "pending":
            return None, MSG.CERT_PENDING_APPROVAL.format(
                tx_id=latest.get("Transaction ID", "-") or "-",
                amount=_format_amount_safe(latest.get("Entered Amount (Ks)", "0")),
            )
        if st == "rejected":
            return None, MSG.CERT_REJECTED
    return None, MSG.NO_CERTIFICATE


def _send_certificate_for_user(
    chat_id: int,
    user: telebot.types.User,
    custom_name: str | None = None,
):
    """Issue a personalized PDF certificate ONLY after Admin confirmation."""
    donation, err_msg = _check_user_certificate_eligibility(user.id)
    if not donation:
        bot.send_message(chat_id, err_msg or MSG.NO_CERTIFICATE)
        return

    wait_msg = bot.send_message(chat_id, MSG.CERTIFICATE_GENERATING)
    try:
        student_id = str(donation.get("Student ID", "")).strip()
        # Use Confirmed Amount first, then student-entered amount, then OCR SS amount
        amount = str(
            donation.get("Confirmed Amount (Ks)")
            or donation.get("Entered Amount (Ks)")
            or donation.get("SS Amount (Ks)")
            or "0"
        ).strip()
        # Use current MMT date at the time of certificate issue
        date_str = ""
        name = (custom_name or "").strip() or _display_name(user)
        fallback = student_id or "Valued Donor"

        pdf_bytes = cert.generate_certificate_pdf(
            name=name,
            amount=amount,
            date_str=date_str,
            fallback_name=fallback,
            student_id=student_id,
            tx_id=str(donation.get("Transaction ID", "") or "").strip(),
        )
        _safe_delete(chat_id, wait_msg.message_id)

        if not pdf_bytes:
            bot.send_message(chat_id, MSG.CERTIFICATE_FAILED)
            return

        doc_buf = io.BytesIO(pdf_bytes)
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", student_id) or str(user.id)
        doc_buf.name = f"Certificate_{safe_id}.pdf"
        bot.send_document(chat_id, doc_buf, caption=MSG.CERTIFICATE_CAPTION)
        sheets.record_certificate_issue(
            student_id=student_id,
            class_name=str(donation.get("Class", "") or ""),
            recipient_name=name,
            amount=amount,
            tx_id=str(donation.get("Transaction ID", "") or "").strip(),
            user_id=user.id,
            issuance_type="Student Download (Custom Name)" if custom_name else "Student Download",
            issued_by=_display_name(user),
        )
    except Exception as e:
        print(f"[cert] send certificate failed: {e}")
        _safe_delete(chat_id, wait_msg.message_id)
        bot.send_message(chat_id, MSG.CERTIFICATE_FAILED)


# ─── Admin, Pending Verification & Category Helpers (Burmese UI) ──────────────

_BC_TARGET_LABELS = {
    "ALL_CHATS": "📢 Group/Channel အားလုံး",
    "Primary": "🧒 မူလတန်း (Primary)",
    "Middle": "📘 အလယ်တန်း (Middle)",
    "High": "🎓 အထက်တန်း (High)",
    "Schoolwide": "🏫 တစ်ကျောင်းလုံး (Schoolwide)",
    "Teachers": "👩‍🏫 ဆရာ/ဆရာမများ (Teachers)",
    "Homework": "📚 အိမ်စာအုပ်စု (Homework)",
    "USERS": "👤 Bot DM အသုံးပြုသူအားလုံး",
    "EVERYONE": "🌟 အားလုံး (Chats + Bot DM Users)",
}

_synced_admin_profiles: set[int] = set()


def _sync_admin_profile_once(user: telebot.types.User | None):
    """Best-effort sync of admin display name & @username into Admins Google Sheet."""
    if not user or user.id in _synced_admin_profiles:
        return
    try:
        full_name = _display_name(user)
        uname = getattr(user, "username", "") or ""
        if sheets.register_or_update_admin(user.id, full_name=full_name, username=uname):
            _synced_admin_profiles.add(user.id)
    except Exception:
        pass


def _category_label(cat: str) -> str:
    return MSG.CATEGORY_LABELS.get(cat, "⚪ အမျိုးအစား မသတ်မှတ်ရသေး")


def _build_admin_home_view(viewer_user_id: int | None = None) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    role = (security.get_admin_role(viewer_user_id) if viewer_user_id else None) or "Super Admin"
    can_fin = role in ("Super Admin", "Finance")
    can_grp = role in ("Super Admin", "Admin")
    is_super = role == "Super Admin"

    pending_cnt = len(sheets.get_pending_donations()) if can_fin else 0
    reports_cnt = len(sheets.get_safety_reports(status_filter="Pending")) if can_grp else 0

    role_line = {
        "Super Admin": "👑 <b>Super Admin</b> (အားလုံး စီမံခန့်ခွဲနိုင်)",
        "Finance": "💳 <b>Finance Officer</b> (အလှူစိစစ်အတည်ပြုခြင်း သီးသန့်)",
        "Admin": "🛡️ <b>Group/Channel Admin</b> (အုပ်စု & သတင်းပို့ချက် စီမံခြင်း သီးသန့်)",
    }.get(role, html.escape(role))

    lines = [
        "👨‍💼 <b>Admin ထိန်းချုပ်ခန်းမ</b>",
        "─────────────────────",
        f"🪪 အဆင့် - {role_line}",
    ]
    if can_fin:
        lines.append(f"⏳ စိစစ်အတည်ပြုရန် အလှူ - <b>{pending_cnt}</b> ခု")
    if can_grp:
        lines.append(f"🚨 ဆုံးဖြတ်ရန် သတင်းပို့ချက် - <b>{reports_cnt}</b> ခု")
    lines.append("\n_(စာရင်းဇယား၊ ငွေလွှဲအကောင့်နှင့် Logs များကို Google Sheets တွင် တိုက်ရိုက်ကြည့်ရှုနိုင်ပါသည်)_")
    text = "\n".join(lines)

    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    top_btns = []
    if can_fin:
        top_btns.append(
            telebot.types.InlineKeyboardButton(
                f"⏳ စိစစ်ရန် ({pending_cnt})",
                callback_data="adm_pending:0",
            )
        )
    if can_grp:
        top_btns.append(
            telebot.types.InlineKeyboardButton(
                f"🚨 သတင်းပို့ချက် ({reports_cnt})",
                callback_data="adm_reports:0",
            )
        )
    if top_btns:
        kb.add(*top_btns)

    kb.add(
        _make_webapp_button(
            "📱 Finance WebApp (Zoom + Approve)"
            if (can_fin and not can_grp)
            else ("📱 Reports WebApp" if (can_grp and not can_fin) else "📱 Admin WebApp (Approve & Reports)"),
            mode="admin",
        ),
    )

    if is_super:
        kb.add(
            telebot.types.InlineKeyboardButton("👥 အရာရှိများ ထည့်/စီမံ", callback_data="adm_officers"),
        )

    if can_grp:
        kb.add(
            telebot.types.InlineKeyboardButton("📢 Broadcast ပို့မည်", callback_data="adm_broadcast"),
            telebot.types.InlineKeyboardButton("➕ Group/Channel ထည့်", callback_data="adm_add_chat"),
        )
        kb.add(
            telebot.types.InlineKeyboardButton("📂 Group / Channel များ", callback_data="mod_chats"),
            telebot.types.InlineKeyboardButton("⚡ Refresh (ms)", callback_data="adm_refresh"),
        )
    else:
        kb.add(telebot.types.InlineKeyboardButton("⚡ Refresh (ms)", callback_data="adm_refresh"))

    return text, kb


def _build_pending_donation_card(
    rec: dict,
    index: int = 0,
    total: int = 1,
    for_tab: bool = True,
) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    row_num = int(rec.get("row_num", 0))
    sid = str(rec.get("Student ID", "-"))
    cls = str(rec.get("Class", "-"))
    method = str(rec.get("Payment Method", "-"))
    ent_amt_raw = str(rec.get("Entered Amount (Ks)", "0"))
    ss_amt_raw = str(rec.get("SS Amount (Ks)", "") or "-")
    tx_id = str(rec.get("Transaction ID", "") or "-")
    from_acc = str(rec.get("From Account", "") or "-")
    to_acc = str(rec.get("To Account", "") or "-")
    tx_dt = str(rec.get("Transaction Date & Time", "") or "-")
    sub_at = str(rec.get("Submitted At", "") or "-")
    sub_by = str(rec.get("Submitted By", "") or "-")
    uid_str = str(rec.get("Telegram User ID", "") or "-")
    ss_link = str(rec.get("Screenshot Link", "") or "").strip()
    match_note = str(rec.get("Amount Match", "") or "")

    ent_fmt = _format_amount_safe(ent_amt_raw)
    ss_fmt = _format_amount_safe(ss_amt_raw) if re.search(r"\d", ss_amt_raw) else "-"

    # Dynamically derive time reliability badge when Sheet note doesn't already include one
    rel_line = match_note.strip()
    if not rel_line:
        rel_eval = vision.assess_receipt_reliability(
            entered_amount=ent_amt_raw,
            extracted={
                "status": "Success" if (re.search(r"\d", ss_amt_raw) and tx_id != "-") else "unknown",
                "amount": re.sub(r"[^0-9]", "", ss_amt_raw),
                "transaction_id": "" if tx_id == "-" else tx_id,
                "date_time": "" if tx_dt == "-" else tx_dt,
                "to_account": "" if to_acc == "-" else to_acc,
                "raw_text": f"{ss_amt_raw} {tx_id} {tx_dt}",
            },
            submitted_dt=vision.parse_mmt_datetime(sub_at),
        )
        rel_line = rel_eval["sheet_note"]

    header = (
        f"⏳ <b>စိစစ်အတည်ပြုရန် အလှူ ({index + 1} / {total})</b>"
        if for_tab
        else "🔔 <b>လှူဒါန်းမှု အသစ် ရောက်ရှိပါသည် (စိစစ်ရန် / Pending)</b>"
    )
    ss_line = (
        f'<a href="{html.escape(ss_link)}">🖼️ Screenshot ကြည့်ရန်</a>'
        if ss_link.startswith("http")
        else html.escape(ss_link or "-")
    )

    text = (
        f"{header}\n"
        f"─────────────────────\n"
        f"🛡️ စစ်ဆေးမှု      : <b>{html.escape(rel_line)}</b>\n"
        f"📄 Sheet Row      : <code>#{row_num}</code>\n"
        f"🎓 Student ID     : <b>{html.escape(sid)}</b> ({html.escape(cls)})\n"
        f"💳 နည်းလမ်း       : <b>{html.escape(_method_label(method))}</b>\n"
        f"🔢 TX ID          : <code>{html.escape(tx_id)}</code>\n"
        f"💰 ကျောင်းသားထည့်ငွေ : <b>{ent_fmt} Ks</b> | OCR SS: <b>{ss_fmt} Ks</b>\n"
        f"📅 ငွေလွှဲချိန် (SS) : <b>{html.escape(tx_dt)}</b>\n"
        f"🕐 ပေးပို့ချိန် (Sent): {html.escape(sub_at)}\n"
        f"🏦 From → To      : {html.escape(from_acc)} → {html.escape(to_acc)}\n"
        f"👤 တင်သူ         : {html.escape(sub_by)} (ID: <code>{html.escape(uid_str)}</code>)\n"
        f"📎 ပုံ             : {ss_line}\n"
        "─────────────────────\n"
        "အတည်ပြုပြီးသည်နှင့် ကျောင်းသားထံ PDF ဂုဏ်ပြုလက်မှတ် အလိုအလျောက် ပေးပို့ပါမည်။"
    )

    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton(
            f"✅ အတည်ပြုမည် ({ent_fmt} Ks)",
            callback_data=f"pend_ok:{row_num}",
        )
    )
    kb.add(
        telebot.types.InlineKeyboardButton("✏️ ပမာဏပြင် + အတည်ပြု", callback_data=f"pend_edit:{row_num}"),
        telebot.types.InlineKeyboardButton("❌ ငြင်းပယ်မည်", callback_data=f"pend_rej:{row_num}"),
    )
    if for_tab:
        if total > 1:
            nav = []
            if index > 0:
                nav.append(telebot.types.InlineKeyboardButton("⬅️ ရှေ့", callback_data=f"adm_pending:{index - 1}"))
            nav.append(telebot.types.InlineKeyboardButton(f"{index + 1}/{total}", callback_data="noop"))
            if index < total - 1:
                nav.append(telebot.types.InlineKeyboardButton("နောက် ➡️", callback_data=f"adm_pending:{index + 1}"))
            kb.row(*nav)
        kb.add(
            telebot.types.InlineKeyboardButton("🔄 ပြန်စစ်မည်", callback_data=f"adm_pending:{index}"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
    else:
        kb.add(
            telebot.types.InlineKeyboardButton(f"📋 စိစစ်ရန် စာရင်း ({total})", callback_data="adm_pending:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home_open"),
        )
    return text, kb


def _build_pending_list_view(page: int = 0) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    pending = sheets.get_pending_donations()
    if not pending:
        kb = telebot.types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            telebot.types.InlineKeyboardButton("🔄 ပြန်စစ်မည်", callback_data="adm_pending:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        return (
            "🎉 <b>စိစစ်ရန် ကျန်ရှိသော အလှူ မရှိတော့ပါ</b>\n\n"
            "လက်ရှိ တင်သွင်းထားသမျှ အားလုံးကို စစ်ဆေးပြီးဖြစ်ပါသည်။",
            kb,
        )
    idx = max(0, min(page, len(pending) - 1))
    return _build_pending_donation_card(pending[idx], index=idx, total=len(pending), for_tab=True)


def _build_safety_report_card(
    rec: dict,
    index: int = 0,
    total: int = 1,
) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    rid = str(rec.get("Report ID", "")).strip()
    ts = str(rec.get("Timestamp", "") or "-")
    chat_title = str(rec.get("Chat Title", rec.get("Chat ID", "-")) or "-")
    cat = str(rec.get("Category", "") or "-")
    sender = str(rec.get("Username", "") or rec.get("Sender Name", "") or rec.get("User ID", "-") or "-")
    mtype = str(rec.get("Media Type", "") or "media")
    reason = str(rec.get("Reason", "") or "-")
    status = str(rec.get("Status", "Pending") or "Pending").strip()
    reviewed_by = str(rec.get("Reviewed By", "") or "")
    badge = "⏳ Pending" if status.lower() == "pending" else html.escape(status)

    text = (
        f"🚨 <b>လုံခြုံရေး သတင်းပို့ချက် ({index + 1} / {total})</b>\n"
        f"─────────────────────\n"
        f"🆔 Report ID    : <code>{html.escape(rid)}</code> [{badge}]\n"
        f"💬 Chat         : <b>{html.escape(chat_title)}</b> ({html.escape(cat)})\n"
        f"👤 ပေးပို့သူ       : {html.escape(sender)}\n"
        f"📎 Media        : <code>{html.escape(mtype)}</code>\n"
        f"⚠️ အကြောင်းရင်း : {html.escape(reason[:160])}\n"
        f"🕐 အချိန်        : <code>{html.escape(ts)}</code>\n"
        + (f"👨‍💼 စစ်ဆေးသူ     : {html.escape(reviewed_by)}\n" if reviewed_by else "")
        + "─────────────────────\n"
        "အိမ်စာအုပ်စုမှ ပုံ/ဗီဒီယို မသင့်လျော်ပါက Admin မှ အတည်ပြု ဖျက်သိမ်းနိုင်ပါသည်။"
    )

    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    if status.lower() == "pending" and rid:
        kb.add(
            telebot.types.InlineKeyboardButton(
                "🗑️ အဖွဲ့ထဲမှ ဖျက်မည်",
                callback_data=f"rep_del:{rid}",
            ),
            telebot.types.InlineKeyboardButton(
                "✅ ပြဿနာမရှိ (Dismiss)",
                callback_data=f"rep_ok:{rid}",
            ),
        )
    if total > 1:
        nav = []
        if index > 0:
            nav.append(telebot.types.InlineKeyboardButton("⬅️ ရှေ့", callback_data=f"adm_reports:{index - 1}"))
        nav.append(telebot.types.InlineKeyboardButton(f"{index + 1}/{total}", callback_data="noop"))
        if index < total - 1:
            nav.append(telebot.types.InlineKeyboardButton("နောက် ➡️", callback_data=f"adm_reports:{index + 1}"))
        kb.row(*nav)
    kb.add(
        telebot.types.InlineKeyboardButton("🔄 ပြန်စစ်မည်", callback_data=f"adm_reports:{index}"),
        telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
    )
    return text, kb


def _build_safety_reports_view(page: int = 0) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    pending_reps = sheets.get_safety_reports(status_filter="Pending", limit=30)
    reports = pending_reps if pending_reps else sheets.get_safety_reports(limit=15)
    if not reports:
        kb = telebot.types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            telebot.types.InlineKeyboardButton("🔄 ပြန်စစ်မည်", callback_data="adm_reports:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        return (
            "✅ <b>စစ်ဆေးရန် ကျန်ရှိသော Media သတင်းပို့ချက် မရှိပါ</b>\n\n"
            "အိမ်စာအုပ်စု (Homework) နှင့် Group/Channel များ လုံခြုံစွာ လည်ပတ်နေပါသည်။",
            kb,
        )
    idx = max(0, min(page, len(reports) - 1))
    return _build_safety_report_card(reports[idx], index=idx, total=len(reports))


def _confirm_and_issue_certificate(
    admin_user: telebot.types.User,
    row_num: int,
    custom_amount: str | None = None,
) -> tuple[bool, str]:
    """
    Confirm a pending donation in Google Sheets (Donations + Monthly tab),
    notify the student politely, and automatically issue their PDF certificate.
    """
    existing = sheets.get_donation_by_row(row_num)
    if not existing:
        return False, "❌ မှတ်တမ်း မတွေ့ရှိပါ။"
    cur_status = str(existing.get("Status", "")).strip().lower()
    if cur_status == "confirmed":
        return False, "ℹ️ ဤလှူဒါန်းမှုကို ယခင်ကတည်းက အတည်ပြုပြီးဖြစ်ပါသည်။"
    if cur_status == "rejected":
        return False, "⚠️ ဤလှူဒါန်းမှုကို ငြင်းပယ်ပြီးသား ဖြစ်ပါသည်။"

    admin_label = _display_name(admin_user)
    confirmed = sheets.confirm_donation(row_num, admin_label, confirmed_amount=custom_amount)
    if not confirmed:
        return False, "❌ Google Sheets တွင် အတည်ပြု မှတ်တမ်းတင်မရပါ။ ထပ်မံကြိုးစားပေးပါ။"

    student_id = str(confirmed.get("Student ID", "")).strip()
    class_name = str(confirmed.get("Class", "")).strip()
    method = str(confirmed.get("Payment Method", "")).strip()
    conf_amt = str(confirmed.get("Confirmed Amount (Ks)", "0")).strip()
    tx_id = str(confirmed.get("Transaction ID", "") or "-").strip()
    uid_str = str(confirmed.get("Telegram User ID", "")).strip()
    sub_by = str(confirmed.get("Submitted By", "")).strip()

    cert_status_line = "⚠️ ကျောင်းသား Telegram ID မရှိသဖြင့် DM မပို့နိုင်ပါ (Sheet တွင် Confirm ပြီး)။"
    if uid_str.isdigit():
        student_uid = int(uid_str)
        student_name = sub_by or student_id or "Valued Donor"
        try:
            chat_info = bot.get_chat(student_uid)
            first = getattr(chat_info, "first_name", "") or ""
            last = getattr(chat_info, "last_name", "") or ""
            full = f"{first} {last}".strip()
            if full:
                student_name = full
        except Exception:
            pass

        try:
            bot.send_message(
                student_uid,
                MSG.CERT_APPROVED_STUDENT.format(
                    student_id=student_id,
                    class_name=class_name,
                    method=_method_label(method),
                    amount=_format_amount_safe(conf_amt),
                    transaction_id=tx_id,
                ),
            )
            pdf_bytes = cert.generate_certificate_pdf(
                name=student_name,
                amount=conf_amt,
                date_str="",
                fallback_name=student_id or "Valued Donor",
                student_id=student_id,
                tx_id=tx_id,
            )
            if pdf_bytes:
                doc_buf = io.BytesIO(pdf_bytes)
                safe_id = re.sub(r"[^A-Za-z0-9_-]", "", student_id) or str(student_uid)
                doc_buf.name = f"Certificate_{safe_id}.pdf"
                custom_kb = telebot.types.InlineKeyboardMarkup()
                custom_kb.add(telebot.types.InlineKeyboardButton(MSG.CERT_CUSTOM_NAME_BUTTON, callback_data="get_cert_custom"))
                bot.send_document(student_uid, doc_buf, caption=MSG.CERTIFICATE_CAPTION, reply_markup=custom_kb)
                sheets.record_certificate_issue(
                    student_id=student_id,
                    class_name=class_name,
                    recipient_name=student_name,
                    amount=conf_amt,
                    tx_id=tx_id,
                    user_id=student_uid,
                    issuance_type="Auto (Admin Confirmed)",
                    issued_by=admin_label,
                )
                cert_status_line = "✅ ကျောင်းသားထံ PDF ဂုဏ်ပြုလက်မှတ် ပေးပို့ပြီးပါပြီ။"
            else:
                cert_status_line = "⚠️ အတည်ပြုစာ ပို့ပြီးသော်လည်း PDF ထုတ်လုပ်မှု မအောင်မြင်ပါ။"
        except Exception as e:
            print(f"[confirm] notify/send cert to {student_uid} failed: {e}")
            cert_status_line = f"⚠️ အတည်ပြုပြီးသော်လည်း ကျောင်းသား DM ထံ မပို့နိုင်ပါ: {html.escape(str(e)[:80])}"

    month_tab = sheets.month_tab_name()
    sheets.log_admin_action(
        getattr(admin_user, "id", ""),
        admin_label,
        "EDIT_CONFIRM_DONATION" if custom_amount is not None else "CONFIRM_DONATION",
        f"{student_id} (TX:{tx_id})",
        f"{class_name} | {method} | {_format_amount_safe(conf_amt)} Ks",
        "Confirmed + Cert Sent" if "ပေးပို့ပြီး" in cert_status_line else "Confirmed",
    )
    return True, (
        f"✅ <b>အတည်ပြုပြီးပါပြီ!</b>\n"
        f"─────────────────────\n"
        f"🎓 Student ID     : <b>{html.escape(student_id)}</b>\n"
        f"💰 အတည်ပြုပမာဏ   : <b>{_format_amount_safe(conf_amt)} Ks</b>\n"
        f"🔢 TX ID          : <code>{html.escape(tx_id)}</code>\n"
        f"👨‍💼 အတည်ပြုသူ     : {html.escape(admin_label)}\n"
        f"📆 Monthly Sheet  : <code>{html.escape(month_tab)}</code> တွင် စာရင်းသွင်းပြီး\n"
        f"🎓 {cert_status_line}"
    )


def _reject_pending_donation(admin_user: telebot.types.User, row_num: int) -> tuple[bool, str]:
    existing = sheets.get_donation_by_row(row_num)
    if not existing:
        return False, "❌ မှတ်တမ်း မတွေ့ရှိပါ။"
    cur_status = str(existing.get("Status", "")).strip().lower()
    if cur_status != "pending":
        return False, f"ℹ️ ဤလှူဒါန်းမှုသည် {existing.get('Status', '')} အခြေအနေ ဖြစ်နေပြီးသား ဖြစ်ပါသည်။"

    admin_label = _display_name(admin_user)
    rejected = sheets.reject_donation(row_num, admin_label)
    if not rejected:
        return False, "❌ ငြင်းပယ်မှု မှတ်တမ်းတင်မရပါ။"

    uid_str = str(rejected.get("Telegram User ID", "")).strip()
    if uid_str.isdigit():
        try:
            bot.send_message(
                int(uid_str),
                MSG.DONATION_REJECTED_STUDENT.format(
                    transaction_id=rejected.get("Transaction ID", "-") or "-",
                    amount=_format_amount_safe(rejected.get("Entered Amount (Ks)", "0")),
                ),
            )
        except Exception:
            pass

    sheets.log_admin_action(
        getattr(admin_user, "id", ""),
        admin_label,
        "REJECT_DONATION",
        f"{rejected.get('Student ID', '')} (TX:{rejected.get('Transaction ID', '-')})",
        f"{rejected.get('Class', '')} | {rejected.get('Payment Method', '')} | {rejected.get('Entered Amount (Ks)', '0')} Ks",
        "Rejected",
    )
    return True, (
        f"❌ <b>ငြင်းပယ်ပြီး (Rejected)</b>\n"
        f"🎓 Student ID: <b>{html.escape(str(rejected.get('Student ID', '')))}</b> | "
        f"TX: <code>{html.escape(str(rejected.get('Transaction ID', '') or '-'))}</code>"
    )


_OFFICER_ROLE_META = {
    "Finance": ("💳", "Finance Officer (ငွေစာရင်း & လှူဒါန်းမှုပိုင်းသာ)"),
    "Admin": ("🛡️", "Admin (Group / Channel စီမံခန့်ခွဲမှုပိုင်းသာ)"),
    "Super Admin": ("👑", "Super Admin (All Access — Finance + Groups + Notifications အစုံ)"),
}


def _build_choose_officer_role_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    text = (
        "➕ <b>အရာရှိအသစ် ထည့်သွင်းရန် — အဆင့် (Category) ရွေးချယ်ပါ</b>\n"
        "─────────────────────\n"
        "1️⃣ <b>💳 Finance Officer</b> — လှူဒါန်းမှု စိစစ်ခြင်း၊ စာရင်းအင်း၊ ငွေလွှဲအကောင့် နှင့် Sheets ပိုင်းကိုသာ မြင်ရ/စစ်နိုင်သည်။\n"
        "2️⃣ <b>🛡️ Admin</b> — Group/Channel ထည့်သွင်းခြင်း၊ Broadcast၊ စည်းကမ်းထိန်းသိမ်းရေး နှင့် Safety Reports ကိုသာ မြင်ရ/စီမံနိုင်သည်။\n"
        "3️⃣ <b>👑 Super Admin</b> — Finance နှင့် Group/Channel နှစ်မျိုးလုံး စီမံနိုင်ပြီး Notification အားလုံး လက်ခံရရှိသည်။\n\n"
        "👇 ထည့်သွင်းလိုသော အမျိုးအစားကို ရွေးချယ်ပါ -"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton("💳 Finance Officer (ငွေစာရင်းသီးသန့်)", callback_data="off_role:Finance"),
        telebot.types.InlineKeyboardButton("🛡️ Admin (Group / Channel သီးသန့်)", callback_data="off_role:Admin"),
        telebot.types.InlineKeyboardButton("👑 Super Admin (အားလုံး + Notification အစုံ)", callback_data="off_role:Super Admin"),
        telebot.types.InlineKeyboardButton("⬅️ အရာရှိစာရင်းသို့", callback_data="adm_officers"),
    )
    return text, kb


def _build_officers_list_view(viewer_uid: int) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    rmap = sheets.get_admin_roles_map(include_env=True)
    sheet_recs = {
        str(r.get("Admin User ID", "")).strip(): r
        for r in sheets.get_admins(active_only=True)
        if str(r.get("Admin User ID", "")).strip().isdigit()
    }

    lines = [
        f"👥 <b>Bot အရာရှိများ (Super Admin / Admin / Finance — {len(rmap)})</b>",
        "─────────────────────",
    ]
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(telebot.types.InlineKeyboardButton("➕ အရာရှိအသစ် ထည့်မည် (Choose Role)", callback_data="adm_add_officer"))

    for uid, role in sorted(rmap.items(), key=lambda x: ({"Super Admin": 0, "Finance": 1, "Admin": 2}.get(x[1], 9), x[0])):
        icon, _ = _OFFICER_ROLE_META.get(role, ("🛡️", role))
        rec = sheet_recs.get(str(uid), {})
        name = str(rec.get("Full Name", "") or rec.get("Username", "") or f"User {uid}")
        env_badge = " [ENV]" if uid in config.ADMIN_IDS else ""
        lines.append(f"{icon} <b>{html.escape(name)}</b> (<code>{uid}</code>){env_badge}\n   └─ Role: <b>{html.escape(role)}</b>")
        if uid != viewer_uid and uid not in config.ADMIN_IDS:
            kb.add(
                telebot.types.InlineKeyboardButton(
                    f"🗑️ ဖယ်မည်: {name[:20]} ({role})",
                    callback_data=f"off_del:{uid}",
                )
            )

    kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
    return "\n".join(lines), kb


def _execute_admin_add_officer(message: telebot.types.Message):
    """Persist new Finance / Group Admin / Super Admin into Admins sheet."""
    user_id = message.from_user.id
    chat_id = message.chat.id
    role = sheets.normalize_admin_role(state.get_data(user_id).get("new_officer_role"), default="Admin")

    fwd_user = getattr(message, "forward_from", None)
    if (fwd_user is None or not isinstance(getattr(fwd_user, "id", None), int)) and getattr(message, "forward_origin", None) is not None:
        fwd_user = getattr(message.forward_origin, "sender_user", None)

    target_uid: int | None = None
    target_name = ""
    target_uname = ""
    fwd_uid = getattr(fwd_user, "id", None) if fwd_user is not None else None
    if isinstance(fwd_uid, int) and fwd_uid > 0:
        target_uid = fwd_uid
        target_name = _display_name(fwd_user)
        target_uname = getattr(fwd_user, "username", "") or ""
    else:
        raw_txt = (getattr(message, "text", None) or "").strip()
        if raw_txt.isdigit():
            target_uid = int(raw_txt)

    if not isinstance(target_uid, int) or target_uid <= 0:
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "❌ Telegram User ID (ဂဏန်းသာ) မှန်ကန်စွာ ထည့်သွင်းပါ (သို့မဟုတ် Privacy မပိတ်ထားသော Message ၁ ခုကို Forward ပို့ပါ)။",
            reply_markup=kb,
        )
        return

    if not target_name:
        try:
            u_info = bot.get_chat(target_uid)
            first = getattr(u_info, "first_name", "") or ""
            last = getattr(u_info, "last_name", "") or ""
            target_name = f"{first} {last}".strip() or getattr(u_info, "username", "") or f"Officer {target_uid}"
            target_uname = getattr(u_info, "username", "") or ""
        except Exception:
            target_name = f"Officer {target_uid}"

    state.reset(user_id)
    adder_name = _display_name(message.from_user)
    ok = sheets.register_or_update_admin(
        user_id=target_uid,
        full_name=target_name,
        username=target_uname,
        role=role,
        status="active",
        added_by=adder_name,
        notes=f"Added via Bot as {role}",
    )
    security.clear_security_caches()
    sheets.clear_caches()
    _sync_bot_commands(bot)
    sheets.log_admin_action(
        user_id,
        adder_name,
        "ADD_OFFICER",
        f"{target_name} ({target_uid})",
        f"Role: {role}",
        "OK" if ok else "Failed",
    )

    icon, r_desc = _OFFICER_ROLE_META.get(role, ("🛡️", role))
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton("👥 အရာရှိစာရင်း ကြည့်မည်", callback_data="adm_officers"),
        telebot.types.InlineKeyboardButton("➕ ထပ်ထည့်မည်", callback_data="adm_add_officer"),
        telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
    )
    if not ok:
        bot.send_message(chat_id, "❌ Google Sheets `Admins` Tab တွင် ထည့်သွင်းမရပါ။", reply_markup=kb)
        return

    try:
        bot.send_message(
            target_uid,
            f"🎉 <b>မင်္ဂလာပါ {html.escape(target_name)}</b>\n\n"
            f"သင့်အား {icon} <b>{html.escape(r_desc)}</b> အဖြစ် ခန့်အပ်လိုက်ပါသည်။\n"
            f"စတင်အသုံးပြုရန် /admin ကို နှိပ်ပါ 👇",
            parse_mode="HTML",
        )
    except Exception:
        pass

    bot.send_message(
        chat_id,
        f"✅ <b>အရာရှိ ထည့်သွင်းပြီးပါပြီ!</b>\n"
        f"─────────────────────\n"
        f"👤 အမည်   : <b>{html.escape(target_name)}</b> (<code>{target_uid}</code>)\n"
        f"{icon} အဆင့်   : <b>{html.escape(r_desc)}</b>\n"
        f"📑 မှတ်တမ်း : <code>Admins</code> Sheet တွင် သိမ်းဆည်းပြီး",
        parse_mode="HTML",
        reply_markup=kb,
    )


def _build_stats_text() -> str:
    daily = sheets.get_daily_stats()
    monthly = sheets.get_monthly_stats()
    if (
        daily["total_count"] == 0
        and monthly["total_count"] == 0
        and daily.get("pending_count", 0) == 0
        and monthly.get("pending_count", 0) == 0
    ):
        return MSG.NO_STATS
    month_title = sheets.month_tab_name()
    return (
        _format_stats_message(daily, f"ယနေ့ ({daily['date']})")
        + "\n\n"
        + _format_stats_message(monthly, f"ဤလ - {month_title}")
    )


def _build_accounts_text(force_refresh: bool = True) -> str:
    accounts = sheets.get_all_accounts(force_refresh=force_refresh)
    if not accounts:
        return "📭 ငွေလွှဲ အကောင့် မရှိသေးပါ။"
    lines = ["💳 <b>ငွေလွှဲ အကောင့်များ (Live)</b>", "─────────────────────"]
    for a in accounts:
        active = "✅" if str(a.get("Active", "")).upper() in ("TRUE", "YES", "1") else "❌"
        cls = html.escape(str(a.get("Class", "")))
        parts = []
        for m in ("KBZ", "Wave", "NUG"):
            num = str(a.get(f"{m} Number", "")).strip()
            name = str(a.get(f"{m} Name", "")).strip()
            if num:
                parts.append(f"   • {_method_label(m)}: {html.escape(name)} | <code>{html.escape(num)}</code>")
        if not parts and a.get("Method"):
            parts.append(
                f"   • {_method_label(str(a.get('Method','')))}: "
                f"{html.escape(str(a.get('Account Name','')))} | "
                f"{html.escape(str(a.get('Account Number','')))}"
            )
        lines.append(f"{active} <b>{cls}</b>\n" + "\n".join(parts))
    return "\n".join(lines)


def _build_mod_logs_text() -> str:
    logs = sheets.get_recent_mod_logs(limit=10)
    if not logs:
        return "📭 စည်းကမ်းချိုးဖောက်မှု မှတ်တမ်း မရှိသေးပါ။"
    lines = ["📜 <b>နောက်ဆုံး စည်းကမ်းမှတ်တမ်းများ</b>", "─────────────────────"]
    for row in logs:
        lines.append(
            f"• <b>{html.escape(str(row.get('Category', '')))}</b> | "
            f"{html.escape(str(row.get('Chat Title', '')))} | "
            f"👤 {html.escape(str(row.get('Username', '')))}\n"
            f"  ⚡ {html.escape(str(row.get('Action', '')))} — {html.escape(str(row.get('Reason', '')))}"
        )
    return "\n".join(lines)


def _build_admin_logs_text() -> str:
    logs = sheets.get_recent_admin_logs(limit=12)
    if not logs:
        return "📭 Admin လုပ်ဆောင်ချက် မှတ်တမ်း မရှိသေးပါ။"
    lines = ["🗂️ <b>နောက်ဆုံး Admin မှတ်တမ်းများ (Admin Logs)</b>", "─────────────────────"]
    for row in logs:
        ts = html.escape(str(row.get("Timestamp", "")))
        adm = html.escape(str(row.get("Admin Name", row.get("Admin ID", ""))))
        act = html.escape(str(row.get("Action", "")))
        tgt = html.escape(str(row.get("Target", "")))
        det = html.escape(str(row.get("Details", "")))
        res = html.escape(str(row.get("Result", "")))
        lines.append(f"• <b>{act}</b> — {adm}\n  🎯 {tgt} | {det}\n  ✅ {res} (<code>{ts}</code>)")
    return "\n".join(lines)


def _build_broadcast_target_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    counts = {cat: len(sheets.get_chat_ids_by_category(cat)) for cat in sheets.CHAT_CATEGORIES}
    all_chats_cnt = len(sheets.get_chat_ids_by_category("ALL_CHATS"))
    text = (
        "📢 <b>Broadcast ပေးပို့မည့် အုပ်စုကို ရွေးချယ်ပါ</b>\n"
        "─────────────────────\n"
        "ပေးပို့လိုသော အတန်းအုပ်စု သို့မဟုတ် အသုံးပြုသူအုပ်စုကို ရွေးချယ်ပါ 👇\n"
        "(စာသား၊ ဓာတ်ပုံ၊ ဗီဒီယို၊ PDF ဖိုင် နှင့် အသံဖိုင်များ ပေးပို့နိုင်ပါသည်)"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton(f"📢 Group/Channel အားလုံး ({all_chats_cnt})", callback_data="bc_target:ALL_CHATS"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton(f"🧒 မူလတန်း ({counts['Primary']})", callback_data="bc_target:Primary"),
        telebot.types.InlineKeyboardButton(f"📘 အလယ်တန်း ({counts['Middle']})", callback_data="bc_target:Middle"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton(f"🎓 အထက်တန်း ({counts['High']})", callback_data="bc_target:High"),
        telebot.types.InlineKeyboardButton(f"🏫 တစ်ကျောင်းလုံး ({counts['Schoolwide']})", callback_data="bc_target:Schoolwide"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton(f"👩‍🏫 ဆရာ/ဆရာမများ ({counts.get('Teachers', 0)})", callback_data="bc_target:Teachers"),
        telebot.types.InlineKeyboardButton(f"📚 အိမ်စာအုပ်စု ({counts.get('Homework', 0)})", callback_data="bc_target:Homework"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("👤 Bot DM သုံးသူများ", callback_data="bc_target:USERS"),
        telebot.types.InlineKeyboardButton("🌟 အားလုံး (Chats + Bot DM)", callback_data="bc_target:EVERYONE"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
    )
    return text, kb


def _build_add_chat_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    bot_uname = security.get_bot_username(bot) or "khantsschoolassistantbot"
    group_url = f"https://t.me/{bot_uname}?startgroup=guard&admin=delete_messages+restrict_members"
    channel_url = f"https://t.me/{bot_uname}?startchannel&admin=delete_messages+post_messages+edit_messages"
    text = (
        "➕ <b>Group / Channel အသစ် ထည့်သွင်းရန်</b>\n"
        "─────────────────────\n"
        "အောက်ပါ ခလုတ်ကို နှိပ်လိုက်ရုံဖြင့် Admin Permission များ (Delete + Restrict) အလိုအလျောက် ရွေးချယ်ပြီးသားဖြင့် Group/Channel ထဲသို့ ထည့်သွင်းနိုင်ပါသည် 👇\n\n"
        "1️⃣ <b>Group ထည့်မည်</b> — Group ရွေးပြီး တစ်ချက်နှိပ်ရုံဖြင့် Admin ခန့်ပြီးသား ဖြစ်မည်။\n"
        "2️⃣ <b>Channel ထည့်မည်</b> — Channel ရွေးပြီး တစ်ချက်နှိပ်ရုံဖြင့် Admin ခန့်ပြီးသား ဖြစ်မည်။\n"
        "3️⃣ <b>ရှိပြီးသား Chat စာရင်းသွင်းမည်</b> — Bot ထည့်ပြီးသား Chat ကို အုပ်စုသတ်မှတ်ရန်။"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton("➕ Group ထည့်မည် (Admin အလိုအလျောက်)", url=group_url),
        telebot.types.InlineKeyboardButton("📢 Channel ထည့်မည် (Admin အလိုအလျောက်)", url=channel_url),
        telebot.types.InlineKeyboardButton("🔗 ရှိပြီးသား Chat စာရင်းသွင်းမည်", callback_data="adm_register_chat"),
        telebot.types.InlineKeyboardButton("📂 Group / Channel များ", callback_data="mod_chats"),
        telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
    )
    return text, kb


def _build_mod_chats_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    chats = sheets.get_monitored_chats(active_only=True)
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(telebot.types.InlineKeyboardButton("➕ Group / Channel ထည့်မည်", callback_data="adm_add_chat"))
    for c in chats:
        cid_str = str(c.get("Chat ID", "")).strip()
        title = str(c.get("Title", cid_str))[:28]
        ctype = str(c.get("Type", ""))
        cat = str(c.get("Category", "")).strip()
        icon = "📢" if ctype == "channel" else "💬"
        cat_tag = _category_label(cat).split(" ")[0] if cat in MSG.CATEGORY_LABELS else "⚪"
        kb.add(telebot.types.InlineKeyboardButton(f"{icon} {title} [{cat_tag}]", callback_data=f"chat_view:{cid_str}"))
    kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
    text = (
        f"📂 <b>စာရင်းသွင်းထားသော Group နှင့် Channel များ ({len(chats)})</b>\n"
        "─────────────────────\n"
        "🛡️ K-12 အကာအကွယ် (Admin-Only Link, EN/MM ဆဲဆိုမှုတားဆီးရေး, Nude-Proof, PDF/Homework ခွင့်ပြု) အလိုအလျောက် အလုပ်လုပ်နေပါသည်။\n\n"
        "အမျိုးအစား (Category) ပြောင်းရန် သို့မဟုတ် ဖယ်ရှားရန် Chat ကို ရွေးချယ်ပါ 👇"
    )
    return text, kb


def _build_chat_category_view(target_id: str, show_back: bool = True) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    title = target_id
    ctype = "group"
    current_cat = ""
    for c in sheets.get_monitored_chats(active_only=True):
        if str(c.get("Chat ID", "")).strip() == target_id:
            title = str(c.get("Title", target_id))
            ctype = str(c.get("Type", "group"))
            current_cat = str(c.get("Category", "")).strip()
            break

    perm_line = ""
    if target_id.lstrip("-").isdigit():
        try:
            perms = security.get_bot_chat_permissions(bot, int(target_id))
            if perms.get("ok"):
                if perms["is_admin"] and perms["can_delete_messages"]:
                    perm_line = "✅ Admin (ဖျက်ခွင့် + ကန့်သတ်ခွင့် ရှိ)"
                elif perms["is_admin"]:
                    perm_line = "⚠️ Admin (Delete Messages ခွင့်ပြုချက် လိုအပ်)"
                else:
                    perm_line = "❌ Admin မဟုတ်သေးပါ (Admin ခန့်ပေးပါ)"
        except Exception:
            pass

    text = (
        f"💬 <b>{html.escape(title)}</b>\n"
        f"🆔 ID: <code>{html.escape(target_id)}</code> | အမျိုးအစား: {html.escape(ctype)}\n"
        f"📂 လက်ရှိအုပ်စု: <b>{_category_label(current_cat)}</b>\n"
        + (f"🤖 Bot အခြေအနေ: {perm_line}\n" if perm_line else "")
        + "─────────────────────\n"
        "👇 Broadcast အတွက် အုပ်စု (Category) ရွေးချယ်ပါ -"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton("🧒 မူလတန်း", callback_data=f"chat_setcat:{target_id}:Primary"),
        telebot.types.InlineKeyboardButton("📘 အလယ်တန်း", callback_data=f"chat_setcat:{target_id}:Middle"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🎓 အထက်တန်း", callback_data=f"chat_setcat:{target_id}:High"),
        telebot.types.InlineKeyboardButton("🏫 တစ်ကျောင်းလုံး", callback_data=f"chat_setcat:{target_id}:Schoolwide"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("👩‍🏫 ဆရာ/ဆရာမများ", callback_data=f"chat_setcat:{target_id}:Teachers"),
        telebot.types.InlineKeyboardButton("📚 အိမ်စာ (0-Cost Guard)", callback_data=f"chat_setcat:{target_id}:Homework"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🗑️ စာရင်းမှ ဖယ်မည်", callback_data=f"chat_remove:{target_id}"),
    )
    if show_back:
        kb.add(
            telebot.types.InlineKeyboardButton("⬅️ Group / Channel များ", callback_data="mod_chats"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
    return text, kb


def _handle_mod_status(chat_id: int):
    text, kb = _build_mod_chats_view()
    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)


def _handle_mod_logs(chat_id: int):
    bot.send_message(chat_id, _build_mod_logs_text(), parse_mode="HTML")


def _handle_unmute(message: telebot.types.Message):
    parts = (message.text or "").split()
    target_uid = None
    target_chat = message.chat.id

    if message.reply_to_message and message.reply_to_message.from_user:
        target_uid = message.reply_to_message.from_user.id
    elif len(parts) >= 2 and parts[1].lstrip("-").isdigit():
        target_uid = int(parts[1])
        if len(parts) >= 3 and parts[2].lstrip("-").isdigit():
            target_chat = int(parts[2])

    if target_uid is None or (message.chat.type == "private" and len(parts) < 3):
        bot.send_message(
            message.chat.id,
            "Group ထဲတွင် User ၏ စာကို Reply ပြန်၍ /unmute (သို့) /unmute <user_id> ဟု ပို့ပါ။",
        )
        return

    try:
        perms = telebot.types.ChatPermissions(
            can_send_messages=True,
            can_send_audios=True,
            can_send_documents=True,
            can_send_photos=True,
            can_send_videos=True,
            can_send_video_notes=True,
            can_send_voice_notes=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=False,
        )
        bot.restrict_chat_member(target_chat, target_uid, permissions=perms)
        state.reset_strikes(target_chat, target_uid)
        sheets.log_admin_action(
            getattr(message.from_user, "id", ""),
            _display_name(message.from_user),
            "UNMUTE_USER",
            f"User {target_uid}",
            f"Chat {target_chat}",
            "Unmuted",
        )
        bot.send_message(message.chat.id, f"✅ User <code>{target_uid}</code> ကို Mute ဖြုတ်ပေးပြီးပါပြီ။", parse_mode="HTML")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Mute ဖြုတ်မရပါ: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


def _execute_admin_broadcast(message: telebot.types.Message):
    """Broadcast any text or media message to the selected target group/category/users."""
    user_id = message.from_user.id
    chat_id = message.chat.id
    data_dict = state.get_data(user_id)
    target = data_dict.get("bc_target", "USERS")
    target_label = _BC_TARGET_LABELS.get(target, target)

    target_ids = broadcast.get_target_ids(target)
    state.reset(user_id)

    if not target_ids:
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.send_message(
            chat_id,
            f"⚠️ <b>{html.escape(target_label)}</b> ထဲတွင် ပေးပို့ရန် Chat/User မရှိသေးပါ။",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    sent, failed = broadcast.broadcast_copy_to_targets(bot, chat_id, message.message_id, target_ids)
    preview = (getattr(message, "text", None) or getattr(message, "caption", None) or getattr(message, "content_type", "media"))[:80]
    sheets.log_admin_action(
        user_id,
        _display_name(message.from_user),
        "BROADCAST",
        target_label,
        preview,
        f"Sent {sent}, Failed {failed}",
    )
    kb = telebot.types.InlineKeyboardMarkup()
    kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
    bot.send_message(
        chat_id,
        f"✅ <b>Broadcast ပေးပို့ပြီးပါပြီ</b>\n"
        f"🎯 အုပ်စု - {html.escape(target_label)}\n"
        f"📤 အောင်မြင် - {sent} ခု"
        + (f"\n⚠️ မအောင်မြင် - {failed} ခု" if failed else ""),
        parse_mode="HTML",
        reply_markup=kb,
    )


def _execute_admin_register_chat(message: telebot.types.Message):
    """Register an existing group/channel via forwarded post, @username, or chat_id."""
    user_id = message.from_user.id
    chat_id = message.chat.id
    text = (getattr(message, "text", None) or "").strip()

    state.reset(user_id)
    fwd_chat = getattr(message, "forward_from_chat", None)
    if not fwd_chat and getattr(message, "forward_origin", None):
        fwd_chat = getattr(message.forward_origin, "chat", None)

    chat_ref: int | str = fwd_chat.id if fwd_chat else text
    if isinstance(chat_ref, str) and chat_ref.lstrip("-").isdigit():
        chat_ref = int(chat_ref)

    if not chat_ref:
        err_text, err_kb = _build_add_chat_view()
        bot.send_message(chat_id, f"❌ Chat ID သို့မဟုတ် Forward Post ပေးပို့ပါ။\n\n{err_text}", parse_mode="HTML", reply_markup=err_kb)
        return

    try:
        chat_obj = bot.get_chat(chat_ref)
        title = getattr(chat_obj, "title", None) or str(chat_obj.id)
        ctype = getattr(chat_obj, "type", "group")
        sheets.register_monitored_chat(chat_obj.id, title, ctype, "active")
        sheets.log_admin_action(
            user_id,
            _display_name(message.from_user),
            "ADD_CHAT",
            f"{title} ({chat_obj.id})",
            ctype,
            "Active",
        )
        s_text, s_kb = _build_chat_category_view(str(chat_obj.id), show_back=True)
        bot.send_message(
            chat_id,
            f"✅ စာရင်းသွင်းပြီးပါပြီ: <b>{html.escape(title)}</b>\n\n{s_text}",
            parse_mode="HTML",
            reply_markup=s_kb,
        )
    except Exception as e:
        err_text, err_kb = _build_add_chat_view()
        bot.send_message(
            chat_id,
            f"❌ Chat မတွေ့ပါ (Bot ကို ထို Group/Channel ထဲ ဦးစွာ ထည့်သွင်းပါ):\n<code>{html.escape(str(e)[:180])}</code>\n\n{err_text}",
            parse_mode="HTML",
            reply_markup=err_kb,
        )


# ─── Group, Supergroup & Channel Guard Handlers ───────────────────────────────

@bot.my_chat_member_handler()
def handle_my_chat_member(event: telebot.types.ChatMemberUpdated):
    """Track whenever the bot is added, promoted, demoted, or removed from any group/channel."""
    chat = event.chat
    new_status = getattr(event.new_chat_member, "status", "unknown")
    title = getattr(chat, "title", None) or str(chat.id)
    ctype = getattr(chat, "type", "group")

    if new_status in ("left", "kicked"):
        sheets.register_monitored_chat(chat.id, title, ctype, new_status)
        return

    sheets.register_monitored_chat(chat.id, title, ctype, "active")
    perms = security.get_bot_chat_permissions(bot, chat.id)
    can_del = perms.get("can_delete_messages", False)
    can_res = perms.get("can_restrict_members", False)
    perm_warn = ""
    if not can_del:
        perm_warn = "\n⚠️ <b>သတိပြုရန်:</b> Link/စာ ဖျက်နိုင်ရန် Bot ကို <b>Delete Messages</b> Admin ခွင့်ပြုချက် ပေးပါ။"
    notice = (
        f"🛡️ <b>K-12 လုံခြုံရေး ချိတ်ဆက်ပြီးပါပြီ</b>\n"
        f"💬 အမည်: <b>{html.escape(title)}</b> (<code>{chat.id}</code>, {ctype})\n"
        f"📌 အခြေအနေ: <code>{new_status}</code> | "
        f"ဖျက်ခွင့်: <b>{'✅' if can_del else '❌'}</b> | "
        f"ကန့်သတ်ခွင့်: <b>{'✅' if can_res else '❌'}</b>"
        f"{perm_warn}\n\n"
        f"👇 <b>Broadcast အတွက် အမျိုးအစား (Category) ရွေးချယ်ပါ -</b>"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton("🧒 မူလတန်း", callback_data=f"chat_setcat:{chat.id}:Primary"),
        telebot.types.InlineKeyboardButton("📘 အလယ်တန်း", callback_data=f"chat_setcat:{chat.id}:Middle"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🎓 အထက်တန်း", callback_data=f"chat_setcat:{chat.id}:High"),
        telebot.types.InlineKeyboardButton("🏫 တစ်ကျောင်းလုံး", callback_data=f"chat_setcat:{chat.id}:Schoolwide"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("👩‍🏫 ဆရာ/ဆရာမများ", callback_data=f"chat_setcat:{chat.id}:Teachers"),
        telebot.types.InlineKeyboardButton("📚 အိမ်စာ (0-Cost Guard)", callback_data=f"chat_setcat:{chat.id}:Homework"),
    )

    recipients = set(security.get_notification_recipients("groups"))
    adder_uid = getattr(getattr(event, "from_user", None), "id", None)
    if adder_uid and security.can_manage_groups(adder_uid):
        recipients.add(adder_uid)

    for admin_id in recipients:
        try:
            bot.send_message(admin_id, notice, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


@bot.chat_member_handler()
def handle_chat_member_update(event: telebot.types.ChatMemberUpdated):
    """Keep admin cache fresh when someone is promoted or demoted."""
    uid = getattr(getattr(event.new_chat_member, "user", None), "id", None)
    security.invalidate_admin_cache(event.chat.id, uid)


@bot.channel_post_handler(content_types=telebot.util.content_type_media)
@bot.edited_channel_post_handler(content_types=telebot.util.content_type_media)
def handle_channel_post(message: telebot.types.Message):
    """Protect all channels the bot is in (nude-proof & severe explicit guard)."""
    eval_res = moderation.evaluate_message(bot, message)
    if eval_res["violating"]:
        moderation.enforce_moderation(bot, message, eval_res)


@bot.edited_message_handler(chat_types=["group", "supergroup"], content_types=telebot.util.content_type_media)
def handle_edited_group_message(message: telebot.types.Message):
    """Prevent members from bypassing rules by editing clean messages into links/harassment."""
    eval_res = moderation.evaluate_message(bot, message)
    if eval_res["violating"]:
        moderation.enforce_moderation(bot, message, eval_res)


@bot.message_handler(chat_types=["group", "supergroup"], content_types=telebot.util.content_type_media)
def handle_group_message(message: telebot.types.Message):
    """
    Guard ALL groups/supergroups the bot is in:
      1. Run link + bilingual harassment + nude-proof media checks first.
      2. If clean and it's an admin command (/admin, /mod_status, /mod_logs, /unmute), run it.
      3. Otherwise remain silent.
    """
    eval_res = moderation.evaluate_message(bot, message)
    if eval_res["violating"]:
        moderation.enforce_moderation(bot, message, eval_res)
        return

    text = (getattr(message, "text", None) or "").strip()
    if not text.startswith("/"):
        return

    cmd = text.split()[0].split("@")[0].lower()
    if cmd not in ("/admin", "/mod_status", "/mod_logs", "/unmute"):
        return

    if not eval_res.get("sender_is_admin"):
        return

    if cmd == "/admin":
        bot.send_message(message.chat.id, MSG.ADMIN_MENU, parse_mode="HTML")
    elif cmd == "/mod_status":
        _handle_mod_status(message.chat.id)
    elif cmd == "/mod_logs":
        _handle_mod_logs(message.chat.id)
    elif cmd == "/unmute":
        _handle_unmute(message)


# ─── Private Chat Commands ────────────────────────────────────────────────────

@bot.message_handler(chat_types=["private"], commands=["start"])
def cmd_start(message: telebot.types.Message):
    user_id  = message.from_user.id
    chat_id  = message.chat.id
    username = message.from_user.username or message.from_user.first_name or str(user_id)

    if not security.is_member_of_allowed_chat(bot, user_id):
        bot.send_message(chat_id, MSG.NOT_MEMBER, reply_markup=telebot.types.ReplyKeyboardRemove())
        return

    state.reset(user_id)
    _send_welcome(bot, chat_id, user_id, username)


@bot.message_handler(chat_types=["private"], commands=["donate"])
def cmd_donate(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    if not security.is_member_of_allowed_chat(bot, user_id):
        bot.send_message(chat_id, MSG.NOT_MEMBER)
        return
    sheets.register_user(user_id, message.from_user.username or message.from_user.first_name or str(user_id))
    state.set_step(user_id, "waiting_student_id")
    kb = telebot.types.InlineKeyboardMarkup()
    kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
    bot.send_message(chat_id, MSG.ASK_STUDENT_ID, reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["cancel"])
def cmd_cancel(message: telebot.types.Message):
    state.reset(message.from_user.id)
    bot.send_message(
        message.chat.id,
        MSG.CANCEL_MSG,
        reply_markup=telebot.types.ReplyKeyboardRemove(),
    )


@bot.message_handler(chat_types=["private"], commands=["certificate", "cert"])
def cmd_certificate(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id

    if not security.is_member_of_allowed_chat(bot, user_id):
        bot.send_message(chat_id, MSG.NOT_MEMBER)
        return

    parts = (message.text or "").split(maxsplit=1)
    custom_name = parts[1].strip() if len(parts) > 1 else None
    _send_certificate_for_user(chat_id, message.from_user, custom_name=custom_name)


@bot.message_handler(chat_types=["private"], commands=["admin"])
def cmd_admin(message: telebot.types.Message):
    uid = message.from_user.id
    if not security.is_admin(uid):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _sync_admin_profile_once(message.from_user)
    text, kb = _build_admin_home_view(uid)
    bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["stats"])
def cmd_stats(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_finance(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ ဤစာရင်းကို Finance / Super Admin များသာ ကြည့်ရှုနိုင်ပါသည်။")
        return
    bot.send_message(message.chat.id, _build_stats_text(), parse_mode="HTML")


@bot.message_handler(chat_types=["private"], commands=["accounts"])
def cmd_accounts(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_finance(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ ဤစာရင်းကို Finance / Super Admin များသာ ကြည့်ရှုနိုင်ပါသည်။")
        return
    acct_txt = _build_accounts_text(force_refresh=True)
    kb = telebot.types.InlineKeyboardMarkup()
    kb.add(
        telebot.types.InlineKeyboardButton("🔄 Refresh (ms)", callback_data="adm_refresh"),
        telebot.types.InlineKeyboardButton("👨‍💼 Admin Panel", callback_data="adm_home_open"),
    )
    if len(acct_txt) <= 1000 and _send_logo_photo(
        message.chat.id,
        "banner",
        caption=acct_txt,
        parse_mode="HTML",
        reply_markup=kb,
        card=False,
    ):
        return
    _send_logo_photo(message.chat.id, "banner", caption="💳 <b>KBZPay | WavePay | NUGPay Accounts</b>", parse_mode="HTML", card=False)
    bot.send_message(message.chat.id, acct_txt, parse_mode="HTML", reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["refresh"])
def cmd_refresh(message: telebot.types.Message):
    user_id = message.from_user.id
    if not security.is_admin(user_id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    res = _perform_millisecond_refresh(sync_commands=True, reload_sheets=True)
    sheets.log_admin_action(
        user_id,
        _display_name(message.from_user),
        "REFRESH_CACHES",
        "Accounts & Commands",
        f"clear={res.get('cache_clear_ms', 0)}ms, total={res.get('total_ms', 0)}ms",
        "OK",
    )
    kb = telebot.types.InlineKeyboardMarkup()
    kb.add(
        telebot.types.InlineKeyboardButton("💳 ငွေလွှဲအကောင့်များ", callback_data="adm_accounts"),
        telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
    )
    bot.send_message(
        message.chat.id,
        f"⚡ <b>Refresh ပြီးပါပြီ!</b>\n"
        f"─────────────────────\n"
        f"🚀 Cache Clear Speed : <b>{res.get('cache_clear_ms', 0)} ms</b>\n"
        f"🔄 Full Live Reload   : <b>{res.get('total_ms', 0)} ms</b>\n"
        f"💳 Accounts Reloaded  : <b>{res.get('accounts_count', 0)}</b> ခု\n"
        f"🔧 Settings Reloaded  : <b>{res.get('settings_count', 0)}</b> ခု\n"
        f"🤖 Commands Synced    : <b>{res.get('commands_synced', 0)}</b> ခု",
        parse_mode="HTML",
        reply_markup=kb,
    )


@bot.message_handler(chat_types=["private"], commands=["broadcast"])
def cmd_broadcast(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_groups(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Broadcast လုပ်ဆောင်ချက်သည် Admin / Super Admin များအတွက်သာ ဖြစ်ပါသည်။")
        return
    text, kb = _build_broadcast_target_view()
    bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["mod_status"])
def cmd_mod_status(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_groups(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Group စည်းကမ်းထိန်းသိမ်းရေးသည် Admin / Super Admin များအတွက်သာ ဖြစ်ပါသည်။")
        return
    _handle_mod_status(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["mod_logs"])
def cmd_mod_logs(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_groups(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Moderation မှတ်တမ်းသည် Admin / Super Admin များအတွက်သာ ဖြစ်ပါသည်။")
        return
    _handle_mod_logs(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["unmute"])
def cmd_unmute(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    if not security.can_manage_groups(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Unmute လုပ်ဆောင်ချက်သည် Admin / Super Admin များအတွက်သာ ဖြစ်ပါသည်။")
        return
    _handle_unmute(message)


# ─── Inline keyboard callbacks ────────────────────────────────────────────────

@bot.callback_query_handler(func=lambda c: True)
def handle_callback(call: telebot.types.CallbackQuery):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    msg_id  = call.message.message_id
    data    = call.data or ""

    _safe_answer_callback(call.id)

    # ── Admin Panel Home, Pending Tab & Burmese Navigation ───────────────────
    if data == "noop":
        return

    if data == "adm_home_open":
        if not security.is_admin(user_id):
            return
        _sync_admin_profile_once(call.from_user)
        state.reset(user_id)
        text, kb = _build_admin_home_view(user_id)
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        return

    if data in ("adm_home", "adm_cancel_input"):
        if not security.is_admin(user_id):
            return
        _sync_admin_profile_once(call.from_user)
        state.reset(user_id)
        text, kb = _build_admin_home_view(user_id)
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("adm_pending:"):
        if not security.can_manage_finance(user_id):
            return
        raw_page = data.split(":", 1)[1]
        page = int(raw_page) if raw_page.isdigit() else 0
        text, kb = _build_pending_list_view(page)
        bot.edit_message_text(
            text, chat_id, msg_id,
            parse_mode="HTML",
            reply_markup=kb,
            disable_web_page_preview=True,
        )
        return

    if data.startswith("adm_reports:"):
        if not security.can_manage_groups(user_id):
            return
        raw_page = data.split(":", 1)[1]
        page = int(raw_page) if raw_page.isdigit() else 0
        text, kb = _build_safety_reports_view(page)
        bot.edit_message_text(
            text, chat_id, msg_id,
            parse_mode="HTML",
            reply_markup=kb,
            disable_web_page_preview=True,
        )
        return

    if data.startswith("rep_view:"):
        if not security.can_manage_groups(user_id):
            return
        rid = data.split(":", 1)[1]
        rec = sheets.get_safety_report_by_id(rid)
        if not rec:
            bot.send_message(chat_id, f"❌ Report <code>{html.escape(rid)}</code> မတွေ့ပါ။", parse_mode="HTML")
            return
        text, kb = _build_safety_report_card(rec, index=0, total=1)
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("rep_del:"):
        if not security.can_manage_groups(user_id):
            return
        rid = data.split(":", 1)[1]
        ok, res_text = moderation.approve_report_removal(
            bot, rid, _display_name(call.from_user), admin_id=user_id,
        )
        rem = len(sheets.get_safety_reports(status_filter="Pending"))
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton(f"🚨 ကျန်ရှိသော သတင်းပို့ချက်များ ({rem})", callback_data="adm_reports:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        try:
            bot.edit_message_text(res_text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            bot.send_message(chat_id, res_text, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("rep_ok:"):
        if not security.can_manage_groups(user_id):
            return
        rid = data.split(":", 1)[1]
        ok, res_text = moderation.dismiss_safety_report(
            rid, _display_name(call.from_user), admin_id=user_id,
        )
        rem = len(sheets.get_safety_reports(status_filter="Pending"))
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton(f"🚨 ကျန်ရှိသော သတင်းပို့ချက်များ ({rem})", callback_data="adm_reports:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        try:
            bot.edit_message_text(res_text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            bot.send_message(chat_id, res_text, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_officers":
        if not security.is_super_admin(user_id):
            return
        text, kb = _build_officers_list_view(user_id)
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_add_officer":
        if not security.is_super_admin(user_id):
            return
        text, kb = _build_choose_officer_role_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("off_role:"):
        if not security.is_super_admin(user_id):
            return
        chosen_role = sheets.normalize_admin_role(data.split(":", 1)[1], default="Admin")
        state.update_data(user_id, new_officer_role=chosen_role)
        state.set_step(user_id, "admin_add_officer_id")
        icon, r_desc = _OFFICER_ROLE_META.get(chosen_role, ("🛡️", chosen_role))
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            f"{icon} <b>ရွေးချယ်ထားသော အဆင့် - {html.escape(r_desc)}</b>\n"
            f"─────────────────────\n"
            f"ထည့်သွင်းလိုသူ၏ <b>Telegram User ID</b> (ဂဏန်း) ကို ရိုက်ထည့်ပါ (သို့မဟုတ်) ထိုသူထံမှ Message ၁ ခုကို <b>Forward</b> လုပ်ပေးပို့ပါ 👇\n"
            f"_(User ID ကို @userinfobot မှ စစ်ဆေးနိုင်ပါသည်)_",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if data.startswith("off_del:"):
        if not security.is_super_admin(user_id):
            return
        tgt_s = data.split(":", 1)[1].strip()
        if tgt_s.isdigit():
            tgt_id = int(tgt_s)
            if tgt_id != user_id and tgt_id not in config.ADMIN_IDS:
                sheets.deactivate_admin(tgt_id, removed_by=_display_name(call.from_user))
                security.clear_security_caches()
                sheets.log_admin_action(
                    user_id, _display_name(call.from_user),
                    "REMOVE_OFFICER", str(tgt_id), "Deactivated", "OK",
                )
        text, kb = _build_officers_list_view(user_id)
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_annual":
        if not security.can_manage_finance(user_id):
            return
        res = sheets.sync_annual_sheet()
        if "error" in res:
            text = f"⚠️ Annual Sheet error: <code>{html.escape(res['error'])}</code>"
        else:
            cls_lines = [
                f"  • {html.escape(cls)}: <b>{amt:,} Ks</b>"
                for cls, amt in sorted(res.get("by_class", {}).items(), key=lambda x: (-x[1], x[0]))
            ]
            text = (
                f"🏆 <b>{html.escape(res['tab_title'])} Summary & Charts Synced</b>\n"
                "─────────────────────\n"
                f"💰 Annual Confirmed Total: <b>{res['annual_total_ks']:,} Ks</b> ({res['confirmed_count']} ခု)\n"
                f"🟦 KBZPay: {res['kbz_total_ks']:,} Ks\n"
                f"🟨 WavePay: {res['wave_total_ks']:,} Ks\n"
                f"🔷 NUGPay: {res['nug_total_ks']:,} Ks\n"
                f"⏳ Pending: {res['pending_ks']:,} Ks | ❌ Rejected: {res['rejected_count']} ခု\n"
                + ("\n<b>🎓 တန်းအလိုက်</b>\n" + "\n".join(cls_lines) if cls_lines else "")
                + "\n\n📈 Google Sheets ထဲတွင် Donut, Stacked Column နှင့် Class Bar Chart ၃ ခုပါ ထည့်သွင်းပြီးပါပြီ (နှစ်စဉ် Dec 30 ကျော်တိုင်း အလိုအလျောက် ထုတ်ပေးပါသည်)။"
            )
        sheets.log_admin_action(
            user_id,
            _display_name(call.from_user),
            "SYNC_ANNUAL",
            res.get("tab_title", sheets.annual_tab_name()),
            f"{res.get('annual_total_ks', 0):,} Ks" if "error" not in res else res.get("error", ""),
            "OK" if "error" not in res else "Error",
        )
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_sync_month":
        if not security.can_manage_finance(user_id):
            return
        sheets.clear_caches()
        sync_res = sheets.sync_and_decorate_all()
        decorated_tabs = sync_res["decorated"]
        synced = sync_res["synced_months"]
        annuals = sync_res["synced_annuals"]
        lines = [
            "📆 <b>Google Sheets & Charts အားလုံး Decorate & Sync ပြီးပါပြီ</b>",
            f"✨ Tabs ({len(decorated_tabs)}): <code>{html.escape(', '.join(decorated_tabs))}</code>",
            "─────────────────────",
        ]
        for s in synced:
            if "error" in s:
                lines.append(f"⚠️ <b>{html.escape(s.get('tab_title', ''))}</b>: {html.escape(s['error'])}")
            else:
                acct_lines = _format_isolated_accounts_lines(
                    s.get("by_account", []),
                    include_zero=False,
                    indent="   ",
                )
                lines.append(
                    f"✅ <b>{html.escape(s.get('tab_title', ''))}</b> "
                    f"({'New' if s.get('created') else 'Updated'})\n"
                    f"   • 💰 Monthly Total: <b>{s.get('monthly_total_ks', 0):,} Ks</b> ({s.get('confirmed_count', 0)} ခု)\n"
                    f"   • 🟦 All KBZ: {s.get('kbz_total_ks', 0):,} Ks | "
                    f"🟨 All Wave: {s.get('wave_total_ks', 0):,} Ks | "
                    f"🔷 All NUG: {s.get('nug_total_ks', 0):,} Ks\n"
                    + ("\n".join(acct_lines) + "\n" if acct_lines else "")
                    + f"   • ⏳ Pending: {s.get('pending_count', 0)} ခု"
                )
        for a in annuals:
            if "error" not in a:
                lines.append(
                    f"🏆 <b>{html.escape(a['tab_title'])}</b>: <b>{a['annual_total_ks']:,} Ks</b> ({a['confirmed_count']} ခု)"
                )
        sheets.log_admin_action(
            user_id,
            _display_name(call.from_user),
            "SYNC_SHEETS",
            f"{len(decorated_tabs)} tabs",
            ", ".join(decorated_tabs[:6]),
            "OK",
        )
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text("\n".join(lines), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("pend_ok:"):
        if not security.can_manage_finance(user_id):
            return
        row_str = data.split(":", 1)[1]
        if not row_str.isdigit():
            return
        ok, res_text = _confirm_and_issue_certificate(call.from_user, int(row_str))
        rem = len(sheets.get_pending_donations())
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton(f"⏳ စိစစ်ရန် ကျန်ရှိ ({rem})", callback_data="adm_pending:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        bot.edit_message_text(res_text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("pend_edit:"):
        if not security.can_manage_finance(user_id):
            return
        row_str = data.split(":", 1)[1]
        if not row_str.isdigit():
            return
        rec = sheets.get_donation_by_row(int(row_str))
        if not rec or str(rec.get("Status", "")).strip().lower() != "pending":
            kb = telebot.types.InlineKeyboardMarkup()
            kb.add(telebot.types.InlineKeyboardButton("⏳ စိစစ်ရန် စာရင်း", callback_data="adm_pending:0"))
            bot.edit_message_text("ℹ️ ဤမှတ်တမ်းကို စစ်ဆေးပြီးသား ဖြစ်နေပါသည်။", chat_id, msg_id, reply_markup=kb)
            return
        state.set_step(user_id, "admin_edit_amount")
        state.update_data(user_id, pending_row_num=int(row_str))
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            f"✏️ <b>အတည်ပြုမည့် ပမာဏ အသစ်ကို ရိုက်ထည့်ပေးပါ</b>\n\n"
            f"🎓 Student ID: <b>{html.escape(str(rec.get('Student ID', '')))}</b>\n"
            f"💰 ကျောင်းသားထည့်ငွေ: {_format_amount_safe(rec.get('Entered Amount (Ks)', '0'))} Ks | "
            f"OCR: {_format_amount_safe(rec.get('SS Amount (Ks)', '0'))} Ks\n\n"
            "မှန်ကန်သော ကျပ်ပမာဏ (ဂဏန်းသာ - ဥပမာ <code>50000</code>) ကို ရိုက်ထည့်ပေးပါ 👇",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if data.startswith("pend_rej:"):
        if not security.can_manage_finance(user_id):
            return
        row_str = data.split(":", 1)[1]
        if not row_str.isdigit():
            return
        ok, res_text = _reject_pending_donation(call.from_user, int(row_str))
        rem = len(sheets.get_pending_donations())
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton(f"⏳ စိစစ်ရန် ကျန်ရှိ ({rem})", callback_data="adm_pending:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        bot.edit_message_text(res_text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_stats":
        if not security.can_manage_finance(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_stats_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_accounts":
        if not security.can_manage_finance(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            telebot.types.InlineKeyboardButton("🔄 Refresh (ms)", callback_data="adm_refresh"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        bot.edit_message_text(_build_accounts_text(force_refresh=True), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_refresh":
        if not security.is_admin(user_id):
            return
        res = _perform_millisecond_refresh(sync_commands=True, reload_sheets=True)
        sheets.log_admin_action(
            user_id,
            _display_name(call.from_user),
            "REFRESH_CACHES",
            "Accounts & Commands",
            f"clear={res.get('cache_clear_ms', 0)}ms, total={res.get('total_ms', 0)}ms",
            "OK",
        )
        kb = telebot.types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            telebot.types.InlineKeyboardButton("🔄 Refresh Again", callback_data="adm_refresh"),
            telebot.types.InlineKeyboardButton("💳 ငွေလွှဲအကောင့်များ", callback_data="adm_accounts"),
        )
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(
            f"⚡ <b>Accounts & Commands ချက်ချင်း Refresh ပြီးပါပြီ!</b>\n"
            f"─────────────────────\n"
            f"🚀 Cache Clear Speed : <b>{res.get('cache_clear_ms', 0)} ms</b>\n"
            f"🔄 Live Reload Total  : <b>{res.get('total_ms', 0)} ms</b>\n"
            f"💳 Accounts           : <b>{res.get('accounts_count', 0)}</b> ခု\n"
            f"🔧 Settings / Keywords: <b>{res.get('settings_count', 0)}</b> ခု\n"
            f"🤖 Bot Commands       : <b>{res.get('commands_synced', 0)}</b> ခု",
            chat_id,
            msg_id,
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if data == "adm_logs":
        if not security.can_manage_groups(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_mod_logs_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_admin_logs":
        if not security.is_super_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_admin_logs_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_broadcast":
        if not security.can_manage_groups(user_id):
            return
        text, kb = _build_broadcast_target_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("bc_target:"):
        if not security.can_manage_groups(user_id):
            return
        target = data.split(":", 1)[1]
        state.update_data(user_id, bc_target=target)
        state.set_step(user_id, "admin_broadcast")
        label = _BC_TARGET_LABELS.get(target, target)
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            f"🎯 ပေးပို့မည့် အုပ်စု - <b>{html.escape(label)}</b>\n\n{MSG.BROADCAST_PROMPT}",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if data == "adm_add_chat":
        if not security.can_manage_groups(user_id):
            return
        text, kb = _build_add_chat_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_register_chat":
        if not security.can_manage_groups(user_id):
            return
        state.set_step(user_id, "admin_register_chat")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "🔗 Bot ထည့်သွင်းပြီးသား Group/Channel ကို စာရင်းသွင်းရန်:\n\n"
            "• ထို Channel/Group မှ Post တစ်ခုကို <b>Forward</b> လုပ်ပို့ပါ (သို့)\n"
            "• <code>@channelusername</code> (သို့) <code>-100...</code> Chat ID ရိုက်ထည့်ပါ 👇",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    # ── Registered Groups/Channels Category Management ────────────────────────
    if data == "mod_chats":
        if not security.can_manage_groups(user_id):
            return
        text, kb = _build_mod_chats_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_view:"):
        if not security.can_manage_groups(user_id):
            return
        target_id = data.split(":", 1)[1]
        text, kb = _build_chat_category_view(target_id, show_back=True)
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_setcat:"):
        if not security.can_manage_groups(user_id):
            return
        _, target_id, category = data.split(":", 2)
        if category in sheets.CHAT_CATEGORIES:
            sheets.set_chat_category(target_id, category)
            sheets.log_admin_action(
                user_id,
                _display_name(call.from_user),
                "SET_CHAT_CATEGORY",
                target_id,
                category,
                "OK",
            )
        text, kb = _build_chat_category_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_remove:"):
        if not security.can_manage_groups(user_id):
            return
        target_id = data.split(":", 1)[1]
        sheets.remove_monitored_chat(target_id)
        sheets.log_admin_action(
            user_id,
            _display_name(call.from_user),
            "REMOVE_CHAT",
            target_id,
            "Removed from monitored list",
            "Removed",
        )
        text, kb = _build_mod_chats_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    # ── Certificate callbacks ─────────────────────────────────────────────────
    if data == "cert_menu":
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        state.reset(user_id)
        donation, err_msg = _check_user_certificate_eligibility(user_id)
        if not donation:
            bot.send_message(chat_id, err_msg or MSG.NO_CERTIFICATE)
            return
        bot.send_message(
            chat_id,
            f"🎓 <b>ဂုဏ်ပြုလက်မှတ် ထုတ်ယူရန်</b>\n"
            f"အသုံးပြုလိုသော ပုံစံကို ရွေးချယ်ပေးပါနော် (Default: <b>{html.escape(_display_name(call.from_user))}</b>):",
            parse_mode="HTML",
            reply_markup=_make_certificate_keyboard(),
        )
        return

    if data == "get_cert":
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        _send_certificate_for_user(chat_id, call.from_user)
        return

    if data == "get_cert_custom":
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        donation, err_msg = _check_user_certificate_eligibility(user_id)
        if not donation:
            bot.send_message(chat_id, err_msg or MSG.NO_CERTIFICATE)
            return
        state.set_step(user_id, "waiting_cert_name")
        bot.send_message(chat_id, MSG.ASK_CERT_NAME)
        return

    # ── begin (after welcome) ─────────────────────────────────────────────────
    if data == "begin":
        state.reset(user_id)
        state.set_step(user_id, "waiting_student_id")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
        bot.send_message(chat_id, MSG.ASK_STUDENT_ID, reply_markup=kb)
        return

    # ── cancel ────────────────────────────────────────────────────────────────
    if data == "cancel":
        state.reset(user_id)
        bot.send_message(chat_id, MSG.CANCEL_MSG)
        return

    # ── class selection ───────────────────────────────────────────────────────
    if data.startswith("class:"):
        class_name = data.split(":", 1)[1]
        state.update_data(user_id, class_name=class_name)

        methods = sheets.get_methods_for_class(class_name)
        if not methods:
            bot.send_message(
                chat_id,
                f"🙏 <b>{html.escape(class_name)}</b> အတွက် ငွေလွှဲ အကောင့် မထည့်သွင်းရသေးပါခင်ဗျ/ရှင်။\n"
                "ကျေးဇူးပြု၍ Admin ထံ ဆက်သွယ်ပေးပါနော်။",
                parse_mode="HTML",
            )
            state.reset(user_id)
            return

        state.set_step(user_id, "waiting_method")
        prompt_caption = f"📚 တန်း - <b>{html.escape(class_name)}</b>\n\n{MSG.CHOOSE_METHOD}"
        method_kb = _make_method_keyboard(methods)
        if not _send_logo_photo(
            chat_id,
            "banner",
            caption=prompt_caption,
            parse_mode="HTML",
            reply_markup=method_kb,
            card=False,
        ):
            bot.send_message(
                chat_id,
                prompt_caption,
                parse_mode="HTML",
                reply_markup=method_kb,
            )
        return

    # ── method selection ──────────────────────────────────────────────────────
    if data.startswith("method:"):
        method = data.split(":", 1)[1]
        state.update_data(user_id, method=method)

        data_dict  = state.get_data(user_id)
        class_name = data_dict.get("class_name", "")
        account    = sheets.get_payment_account(class_name, method)

        if account is None:
            bot.send_message(chat_id, MSG.NO_ACCOUNT.format(_method_label(method)))
            return

        state.update_data(
            user_id,
            account_name=account["account_name"],
            account_number=account["account_number"],
        )

        m_upper = method.upper()
        if "NUG" in m_upper:
            account_text = MSG.SHOW_ACCOUNT_NUG.format(
                account_name=account["account_name"],
                account_number=account["account_number"],
            )
        else:
            account_text = MSG.SHOW_ACCOUNT_WAVE.format(
                account_name=account["account_name"],
                account_number=account["account_number"],
            )
            if "KBZ" in m_upper:
                account_text = account_text.replace("✅ WavePay / KBZPay", "🟦 KBZPay")
            elif "WAVE" in m_upper:
                account_text = account_text.replace("✅ WavePay / KBZPay", "🟨 WavePay")

        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))

        if not _send_logo_photo(chat_id, method, caption=account_text, reply_markup=kb, card=True):
            bot.send_message(chat_id, account_text, reply_markup=kb)

        state.set_step(user_id, "waiting_amount")
        bot.send_message(chat_id, MSG.ASK_AMOUNT)
        return


# ─── Private Text message handler ─────────────────────────────────────────────

@bot.message_handler(chat_types=["private"], content_types=["text"])
def handle_text(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    text    = (message.text or "").strip()

    # ── Cancel & Legacy Cached Reply-Keyboard Cleanup Actions ──────────────────
    if text in (MSG.BTN_CANCEL, "/cancel"):
        state.reset(user_id)
        bot.send_message(
            chat_id,
            MSG.CANCEL_MSG,
            reply_markup=telebot.types.ReplyKeyboardRemove(),
        )
        return

    if text == MSG.BTN_DONATE:
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        state.reset(user_id)
        username = message.from_user.username or message.from_user.first_name or str(user_id)
        _send_welcome(bot, chat_id, user_id, username)
        return

    if text == MSG.BTN_CERT_MENU:
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        state.reset(user_id)
        donation, err_msg = _check_user_certificate_eligibility(user_id)
        if not donation:
            bot.send_message(
                chat_id,
                err_msg or MSG.NO_CERTIFICATE,
                reply_markup=telebot.types.ReplyKeyboardRemove(),
            )
            return
        bot.send_message(
            chat_id,
            "🎓 ဂုဏ်ပြုလက်မှတ် ရွေးချယ်မှုများ 👇",
            reply_markup=telebot.types.ReplyKeyboardRemove(),
        )
        bot.send_message(
            chat_id,
            f"🎓 <b>ဂုဏ်ပြုလက်မှတ် ထုတ်ယူရန်</b>\n"
            f"အသုံးပြုလိုသော ပုံစံကို ရွေးချယ်ပေးပါနော် (Default: <b>{html.escape(_display_name(message.from_user))}</b>):",
            parse_mode="HTML",
            reply_markup=_make_certificate_keyboard(),
        )
        return

    if text == MSG.BTN_ADMIN_PANEL:
        if not security.is_admin(user_id):
            bot.send_message(chat_id, MSG.NOT_ADMIN, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        _sync_admin_profile_once(message.from_user)
        state.reset(user_id)
        _safe_delete(chat_id, processing_msg.message_id)
        p_text, p_kb = _build_admin_home_view(user_id)
        bot.send_message(chat_id, p_text, parse_mode="HTML", reply_markup=p_kb)
        return

    step = state.get_step(user_id)

    # ── Super Admin: add Finance / Group Admin / Super Admin officer ──────────
    if step == "admin_add_officer_id" and security.is_super_admin(user_id):
        _execute_admin_add_officer(message)
        return

    # ── Admin pending amount override & confirm ───────────────────────────────
    if step == "admin_edit_amount" and security.can_manage_finance(user_id):
        amount_raw = re.sub(r"[^0-9]", "", text)
        if not amount_raw or int(amount_raw) <= 0:
            bot.send_message(chat_id, MSG.INVALID_AMOUNT)
            return
        row_num = int(state.get_data(user_id).get("pending_row_num", 0))
        state.reset(user_id)
        ok, res_text = _confirm_and_issue_certificate(message.from_user, row_num, custom_amount=amount_raw)
        rem = len(sheets.get_pending_donations())
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton(f"⏳ စိစစ်ရန် ကျန်ရှိ ({rem})", callback_data="adm_pending:0"),
            telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"),
        )
        bot.send_message(chat_id, res_text, parse_mode="HTML", reply_markup=kb)
        return

    # ── Admin broadcast input (text) ──────────────────────────────────────────
    if step == "admin_broadcast" and security.can_manage_groups(user_id):
        _execute_admin_broadcast(message)
        return

    if step == "admin_register_chat" and security.can_manage_groups(user_id):
        _execute_admin_register_chat(message)
        return

    # ── Custom certificate name input ─────────────────────────────────────────
    if step == "waiting_cert_name":
        state.reset(user_id)
        _send_certificate_for_user(chat_id, message.from_user, custom_name=text)
        return

    # ── Student ID input (also auto-detected if typed directly from idle!) ───
    looks_like_direct_student_id = (
        step == "idle"
        and bool(re.match(r"^[A-Za-z][A-Za-z0-9-]{1,15}$", text))
        and bool(re.search(r"\d", text))
        and security.is_member_of_allowed_chat(bot, user_id)
    )
    if step == "waiting_student_id" or looks_like_direct_student_id:
        normalized = _normalize_student_id(text)
        if len(normalized) < 3:
            bot.send_message(chat_id, MSG.INVALID_STUDENT_ID)
            return
        state.update_data(user_id, student_id=normalized)
        classes = sheets.get_all_classes(active_only=True)
        if not classes:
            state.reset(user_id)
            bot.send_message(
                chat_id,
                "🙏 ယခုလက်ရှိ ငွေလွှဲလက်ခံမည့် တန်း (Class) စာရင်း မထည့်သွင်းရသေးပါခင်ဗျ/ရှင်။\n"
                "ကျေးဇူးပြု၍ Admin ထံ ဆက်သွယ်ပေးပါနော် 🙏",
            )
            return

        state.set_step(user_id, "waiting_class")
        kb = _make_class_keyboard(classes)
        bot.send_message(
            chat_id,
            f"🎓 Student ID - <b>{normalized}</b>\n\n{MSG.CHOOSE_CLASS}",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    # ── Amount input ──────────────────────────────────────────────────────────
    if step == "waiting_amount":
        amount_raw = re.sub(r"[^0-9]", "", text)
        if not amount_raw or int(amount_raw) <= 0:
            bot.send_message(chat_id, MSG.INVALID_AMOUNT)
            return
        state.update_data(user_id, entered_amount=amount_raw)
        state.set_step(user_id, "waiting_screenshot")
        bot.send_message(chat_id, MSG.ASK_SCREENSHOT)
        return

    # ── Unexpected text ───────────────────────────────────────────────────────
    if step == "idle":
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        username = message.from_user.username or message.from_user.first_name or str(user_id)
        _send_welcome(bot, chat_id, user_id, username)
    else:
        cancel_kb = telebot.types.InlineKeyboardMarkup()
        cancel_kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
        bot.send_message(
            chat_id,
            "⚠️ ကျေးဇူးပြု၍ မှန်ကန်သော အချက်အလက် ပေးပို့ပေးပါနော် (သို့မဟုတ် /cancel နှိပ်၍ ပယ်ဖျက်နိုင်ပါသည်)",
            reply_markup=cancel_kb,
        )


# ─── Private Photo & Media handlers (donation screenshot + admin media broadcast)

@bot.message_handler(chat_types=["private"], content_types=["photo"])
def handle_photo(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    step    = state.get_step(user_id)

    if step == "admin_broadcast" and security.can_manage_groups(user_id):
        _execute_admin_broadcast(message)
        return

    if step == "admin_register_chat" and security.can_manage_groups(user_id):
        _execute_admin_register_chat(message)
        return

    if step != "waiting_screenshot":
        bot.send_message(chat_id, "🙏 ယခု Screenshot ပေးပို့ရန် မလိုအပ်သေးပါခင်ဗျ/ရှင်။ /start နှိပ်၍ ပြန်လည်စတင်ပေးပါနော်။")
        return

    wait = state.check_rate_limit(user_id, config.RATE_LIMIT_SECONDS)
    if wait:
        bot.send_message(chat_id, MSG.RATE_LIMITED.format(seconds=wait))
        return

    state.set_step(user_id, "processing")
    processing_msg = bot.send_message(chat_id, MSG.PROCESSING)

    try:
        data_dict      = state.get_data(user_id)
        student_id     = data_dict.get("student_id", "")
        class_name     = data_dict.get("class_name", "")
        method         = data_dict.get("method", "")
        entered_amount = data_dict.get("entered_amount", "")
        account_name   = data_dict.get("account_name", "")
        account_number = data_dict.get("account_number", "")

        # ── Download photo ────────────────────────────────────────────────────
        photo       = max(message.photo, key=lambda p: p.file_size or 0)
        file_info   = bot.get_file(photo.file_id)
        image_bytes = bot.download_file(file_info.file_path)

        # ── OCR extraction (allow blurry / phone-shot photos through to Manual Review!)
        extracted = extract_payment_info(image_bytes)

        if extracted.get("status") == "Failed":
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, MSG.NOT_SUCCESS.format(
                status=extracted.get("status", "unknown")
            ))
            state.set_step(user_id, "waiting_screenshot")
            return

        # ── Duplicate TX check ─────────────────────────────────────────────────
        tx_id = extracted.get("transaction_id", "")
        if tx_id and sheets.is_duplicate_transaction(tx_id, student_id):
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, MSG.DUPLICATE_TX)
            state.reset(user_id)
            return

        # ── Perceptual Image Hashing (pHash/dHash) + Anti-Edit Integrity Check ─
        known_hashes = sheets.get_known_receipt_hashes()
        integrity = phash.analyze_receipt_integrity(
            image_bytes=image_bytes,
            entered_amount=str(entered_amount),
            extracted=extracted,
            known_hashes=known_hashes,
        )
        if integrity.get("is_duplicate_image"):
            _safe_delete(chat_id, processing_msg.message_id)
            matched_sid = html.escape(str(integrity.get("matched_sid", "-") or "-"))
            matched_tx = html.escape(str(integrity.get("matched_tx", "-") or "-"))
            bot.send_message(
                chat_id,
                "⚠️ <b>ဤပြေစာပုံ (သို့မဟုတ် ဖြတ်တောက်/ပြုပြင်ထားသော မိတ္တူပုံ) ကို ယခင်က တင်သွင်းပြီး ဖြစ်နေပါသည်</b>\n\n"
                f"🔍 pHash တူညီမှု: Hamming Distance <code>{integrity.get('match_distance', 0)}</code> "
                f"(Student: <code>{matched_sid}</code> | TX: <code>{matched_tx}</code>)\n"
                "ကျေးဇူးပြု၍ လတ်တလော ငွေလွှဲထားသော Screenshot အစစ်အမှန်ကိုသာ ပေးပို့ပေးပါ။",
                parse_mode="HTML",
            )
            state.reset(user_id)
            return
        ss_dhash = integrity.get("dhash", "")
        ss_center_dhash = integrity.get("center_dhash", "")
        edit_flags = integrity.get("edit_flags", [])

        # ── Receipt Reliability Evaluation (TX ID, Amount, Time <= SS sent time, Blurry Check)
        reliability = vision.assess_receipt_reliability(
            entered_amount=str(entered_amount),
            extracted=extracted,
            expected_account=account_number,
            submitted_dt=sheets._mmt_now(),
            edit_flags=edit_flags,
        )

        # Reject only when receipt was clearly readable AND explicitly points to a different account
        to_account = extracted.get("to_account", "")
        if (
            not reliability["is_blurry_or_unreadable"]
            and extracted.get("status") == "Success"
            and not _accounts_match(account_number, extracted)
        ):
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, MSG.WRONG_ACCOUNT.format(
                expected=account_number,
                found=to_account or "-",
            ))
            state.set_step(user_id, "waiting_screenshot")
            return
        to_account = sheets._normalize_myanmar_phone_display(to_account or account_number)

        # ── Upload to Drive ────────────────────────────────────────────────────
        method_prefix = method.lower().replace("pay", "")  # kbz, wave, nug
        filename = f"{method_prefix}_{student_id}_{int(time.time())}.jpg"
        screenshot_link = upload_screenshot(image_bytes, filename)

        # ── Save to Sheets ─────────────────────────────────────────────────────
        username  = message.from_user.username or message.from_user.first_name or str(user_id)
        ss_amount = extracted.get("amount", "")

        saved = sheets.append_donation(
            student_id     = student_id,
            class_name     = class_name,
            method         = method,
            entered_amount = entered_amount,
            ss_amount      = ss_amount,
            date_time      = extracted.get("date_time", ""),
            from_account   = extracted.get("from_account", ""),
            to_account     = to_account,
            transaction_id = tx_id,
            screenshot_link= screenshot_link,
            submitted_by   = username,
            user_id        = user_id,
            match_note     = reliability["sheet_note"],
        )

        if not saved:
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, "🙏 အားနာပါသည် — မှတ်တမ်း တင်မရသေးပါသဖြင့် ထပ်မံကြိုးစားပေးပါနော်။")
            state.set_step(user_id, "waiting_screenshot")
            return

        if ss_dhash:
            try:
                sheets.save_receipt_hash(
                    student_id=student_id,
                    tx_id=tx_id,
                    dhash=ss_dhash,
                    center_dhash=ss_center_dhash,
                    edit_flags=", ".join(edit_flags),
                    user_id=user_id,
                )
            except Exception as ph_err:
                print(f"[phash] save failed: {ph_err}")

        _safe_delete(chat_id, processing_msg.message_id)

        if reliability["is_blurry_or_unreadable"]:
            bot.send_message(
                chat_id,
                "📸 <b>ပုံမှုန်ဝါးနေခြင်း (သို့) အခြားဖုန်းမျက်နှာပြင်မှ ရိုက်ထားပုံဖြစ်၍ Bot မှ အပြည့်အဝ မဖတ်နိုင်ပါ</b>\n\n"
                "သို့သော် Finance / Admin များထံ ပုံကို တိုက်ရိုက်ပေးပို့ထားပြီး ဖြစ်ပါသဖြင့် Admin မှ ပုံကြည့်၍ ကိုယ်တိုင် စစ်ဆေးအတည်ပြုပေးပါမည် 🙏",
                parse_mode="HTML",
            )
        elif not ss_amount or not tx_id:
            raw_text = extracted.get("raw_text", "No raw text")
            bot.send_message(
                chat_id,
                f"ℹ️ OCR မှ အချက်အလက်အချို့ မပြည့်စုံသော်လည်း Admin မှ ကိုယ်တိုင်စစ်ဆေးပေးပါမည် 🙏\n\n<pre>{html.escape(raw_text[:800])}</pre>",
                parse_mode="HTML",
            )

        state.record_submission(user_id)
        state.reset(user_id)

        # ── Build polite pending-verification receipt (Certificate issued ONLY after Admin confirms)
        thank_you_tpl = sheets.get_setting("thank_you_message", MSG.DEFAULT_THANK_YOU)
        thank_you = thank_you_tpl.format(
            student_id     = student_id,
            class_name     = class_name,
            method         = _method_label(method),
            amount         = f"{int(entered_amount):,}",
            account_name   = account_name,
            transaction_id = tx_id or "-",
            date_time      = extracted.get("date_time", "-"),
        )
        if "စိစစ်" not in thank_you and "အတည်ပြု" not in thank_you:
            thank_you = f"{thank_you}\n\n{MSG.PENDING_NOTICE}"

        bot.send_message(chat_id, thank_you)

        if ss_amount and entered_amount and str(ss_amount).strip() != str(entered_amount).strip():
            bot.send_message(chat_id, MSG.AMOUNT_NOTE)

        # ── Notify Finance Officers + Super Admins ONLY (never Group-only Admins!) ─
        try:
            pending_list = sheets.get_pending_donations()
            latest_pending = None
            for rec in reversed(pending_list):
                if str(rec.get("Telegram User ID", "")).strip() == str(user_id) and str(rec.get("Student ID", "")).strip() == student_id:
                    latest_pending = rec
                    break
            if latest_pending:
                alert_text, alert_kb = _build_pending_donation_card(
                    latest_pending,
                    index=0,
                    total=len(pending_list),
                    for_tab=False,
                )
                extra_diag = []
                if reliability["issues"]:
                    extra_diag.append(
                        f"📋 <b>စစ်ဆေးတွေ့ရှိချက်:</b>\n"
                        + "\n".join(f"  • {html.escape(iss)}" for iss in reliability["issues"])
                    )
                extra_diag.append(f"💡 <i>{html.escape(reliability['admin_guidance'])}</i>")
                alert_text += "\n\n" + "\n".join(extra_diag)

                finance_recipients = security.get_notification_recipients("finance")
                needs_photo_watch = reliability["status"] != "RELIABLE"
                for aid in finance_recipients:
                    if needs_photo_watch and getattr(photo, "file_id", None):
                        try:
                            bot.send_photo(
                                aid,
                                photo.file_id,
                                caption=f"👁️ Manual Check Receipt Preview — Row #{latest_pending.get('row_num', '-')}",
                            )
                        except Exception:
                            pass
                    try:
                        bot.send_message(
                            aid,
                            alert_text,
                            parse_mode="HTML",
                            reply_markup=alert_kb,
                            disable_web_page_preview=True,
                        )
                    except Exception:
                        pass
        except Exception as notify_err:
            print(f"[webhook] admin pending notification skipped: {notify_err}")

    except Exception as e:
        print(f"[webhook] handle_photo error: {e}")
        _safe_delete(chat_id, processing_msg.message_id)
        bot.send_message(chat_id, "🙏 အားနာပါသည် — အမှားအယွင်းတစ်ခု ဖြစ်ပွားနေပါသဖြင့် ထပ်မံကြိုးစားပေးပါနော်။")
        state.set_step(user_id, "waiting_screenshot")


@bot.message_handler(
    chat_types=["private"],
    content_types=["video", "document", "audio", "voice", "animation", "video_note", "sticker"],
)
def handle_private_media(message: telebot.types.Message):
    """Handle non-photo media in DM (used for admin media broadcast & forwarded chat registration)."""
    user_id = message.from_user.id
    chat_id = message.chat.id
    step = state.get_step(user_id)

    if step == "admin_broadcast" and security.is_admin(user_id):
        _execute_admin_broadcast(message)
        return

    if step == "admin_register_chat" and security.is_admin(user_id):
        _execute_admin_register_chat(message)
        return

    bot.send_message(
        chat_id,
        "👋 စတင်အသုံးပြုရန် /start ကို နှိပ်ပါ။",
        reply_markup=telebot.types.ReplyKeyboardRemove(),
    )


# ─── Vercel HTTP Handler ───────────────────────────────────────────────────────

class handler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass  # suppress noisy access logs

    def _send(self, status: int, body: str):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        data: bytes,
        cache_control: str | None = None,
    ):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    def _original_path(self) -> str:
        """Get the original request path before Vercel rewrites it."""
        uri = self.headers.get("X-Forwarded-Uri", "") or self.headers.get("X-Now-Route-Matches", "")
        if uri:
            return uri.split("?")[0]
        return self.path.split("?")[0]

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        raw = self.headers.get("X-Forwarded-Uri", "") or self.path
        parsed = urlparse(raw)
        path = parsed.path
        qs = parse_qs(parsed.query)
        force = "1" in qs.get("force", [])

        logo_vals = qs.get("logo", [])
        if logo_vals:
            logo_path = _resolve_logo_path(logo_vals[0], card=False)
            if logo_path:
                with open(logo_path, "rb") as f:
                    self._send_bytes(200, "image/png", f.read(), cache_control="public, max-age=86400")
            else:
                self._send(404, json.dumps({"ok": False, "error": "Logo not found"}))
            return

        if "refresh" in path or "1" in qs.get("refresh", []):
            try:
                res = _perform_millisecond_refresh(sync_commands=True, reload_sheets=True)
                self._send(200, json.dumps({"ok": True, **res}, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        if "setup" in path:
            try:
                sheets.setup_sheets()
                cmds = _sync_bot_commands(bot)
                self._send(200, json.dumps({
                    "ok": True,
                    "msg": "Sheets setup complete — Donations, Admins, and monthly summary tabs initialized",
                    "current_month_tab": sheets.month_tab_name(),
                    "admins_count": len(sheets.get_admins(active_only=True)),
                    "commands_synced": cmds,
                }, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        if "cron" in path:
            cron_secret = os.getenv("CRON_SECRET", "").strip()
            if cron_secret and self.headers.get("Authorization", "").strip() != f"Bearer {cron_secret}":
                self._send(401, json.dumps({"ok": False, "error": "Unauthorized"}))
                return
            try:
                sync_res = sheets.setup_sheets()
                self._send(200, json.dumps({
                    "ok": True,
                    "current_month_tab": sheets.month_tab_name(),
                    "synced_months": sync_res.get("synced_months", []),
                    "synced_annuals": sync_res.get("synced_annuals", []),
                }, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        if "/verify" in path or path.endswith("verify"):
            try:
                from api.verify import render_verify_html
                status, html_body = render_verify_html(qs)
                self._send_bytes(status, "text/html; charset=utf-8", html_body.encode("utf-8"), cache_control="no-store")
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        if "/webapp" in path or path.endswith("webapp"):
            try:
                from api import webapp as webapp_mod
                action = (qs.get("action", [""])[0] or "").strip()
                if not action:
                    mode = (qs.get("mode", [""])[0] or "").strip()
                    html_body = webapp_mod.render_webapp_html(mode)
                    self._send_bytes(200, "text/html; charset=utf-8", html_body.encode("utf-8"), cache_control="no-store")
                    return
                raw_init = (
                    self.headers.get("X-Telegram-Init-Data", "").strip()
                    or (qs.get("initData", [""])[0] if qs else "").strip()
                )
                auth = webapp_mod.verify_telegram_init_data(raw_init)
                if not auth:
                    self._send(403, json.dumps({"ok": False, "error": "Invalid or missing Telegram initData"}))
                    return
                if action == "bootstrap":
                    self._send(200, json.dumps(webapp_mod.build_bootstrap_payload(auth), ensure_ascii=False))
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
                        self._send(403, json.dumps({"ok": False, "error": "Insufficient role for image access"}))
                        return
                    raw_img, mime = webapp_mod._fetch_proxy_image(kind, ref)
                    if not raw_img:
                        self._send(404, json.dumps({"ok": False, "error": "Image unavailable"}))
                        return
                    self._send_bytes(200, mime or "image/jpeg", raw_img, cache_control="no-store")
                    return
                self._send(400, json.dumps({"ok": False, "error": "Unknown action"}))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        if "seed" in path:
            try:
                from api.seed import seed_sheets
                results = seed_sheets(force=force)
                self._send(200, json.dumps({"ok": True, "results": results}))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return

        self._send(200, json.dumps({
            "ok": True,
            "msg": "DonatingBot is running",
            "path": path,
        }))

    def do_POST(self):
        from urllib.parse import urlparse, parse_qs
        raw_uri = self.headers.get("X-Forwarded-Uri", "") or getattr(self, "path", "/")
        parsed = urlparse(raw_uri)
        path = parsed.path

        if "/webapp" in path or path.endswith("webapp"):
            try:
                from api import webapp as webapp_mod
                qs = parse_qs(parsed.query)
                raw_init = (
                    self.headers.get("X-Telegram-Init-Data", "").strip()
                    or (qs.get("initData", [""])[0] if qs else "").strip()
                )
                auth = webapp_mod.verify_telegram_init_data(raw_init)
                if not auth:
                    self._send(403, json.dumps({"ok": False, "error": "Invalid or missing Telegram initData"}))
                    return
                content_length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
                payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                status, resp = webapp_mod.handle_webapp_action(auth, payload if isinstance(payload, dict) else {})
                self._send(status, json.dumps(resp, ensure_ascii=False))
            except Exception as e:
                self._send(400, json.dumps({"ok": False, "error": str(e)}))
            return

        if config.WEBHOOK_SECRET:
            secret_header = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if secret_header != config.WEBHOOK_SECRET:
                self._send(403, json.dumps({"ok": False, "error": "Forbidden"}))
                return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            update = telebot.types.Update.de_json(json.loads(body))
            bot.process_new_updates([update])
            self._send(200, json.dumps({"ok": True}))
        except Exception as e:
            print(f"[webhook] process error: {e}")
            self._send(200, json.dumps({"ok": True}))  # always 200 to Telegram


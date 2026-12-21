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
import re
import time
import telebot
from http.server import BaseHTTPRequestHandler

from lib import broadcast, cert, config, moderation, security, sheets, state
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
    kb = telebot.types.InlineKeyboardMarkup(row_width=3)
    buttons = [
        telebot.types.InlineKeyboardButton(c, callback_data=f"class:{c}")
        for c in classes
    ]
    kb.add(*buttons)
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
    """Return a nice emoji label for any payment method."""
    m = (method or "").upper()
    if "WAVE" in m:
        return MSG.WAVE_LABEL
    if "NUG" in m:
        return MSG.NUG_LABEL
    if "KBZ" in m:
        return "🏦 KBZPay"
    if "CB" in m:
        return "🏦 CBPay"
    if "AYA" in m:
        return "🏦 AYAPay"
    return f"💳 {method}"


def _make_main_reply_keyboard(user_id: int) -> telebot.types.ReplyKeyboardMarkup:
    """Persistent bottom button menu for Private DM users (and Admin Panel button for admins)."""
    kb = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(
        telebot.types.KeyboardButton(MSG.BTN_DONATE),
        telebot.types.KeyboardButton(MSG.BTN_CERT_MENU),
    )
    if security.is_admin(user_id):
        kb.row(
            telebot.types.KeyboardButton(MSG.BTN_ADMIN_PANEL),
            telebot.types.KeyboardButton(MSG.BTN_CANCEL),
        )
    else:
        kb.row(telebot.types.KeyboardButton(MSG.BTN_CANCEL))
    return kb


def _make_start_keyboard() -> telebot.types.InlineKeyboardMarkup:
    kb = telebot.types.InlineKeyboardMarkup()
    kb.add(telebot.types.InlineKeyboardButton(MSG.START_BUTTON, callback_data="begin"))
    return kb


def _make_certificate_keyboard() -> telebot.types.InlineKeyboardMarkup:
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton(MSG.CERT_BUTTON, callback_data="get_cert"),
        telebot.types.InlineKeyboardButton(MSG.CERT_CUSTOM_NAME_BUTTON, callback_data="get_cert_custom"),
    )
    return kb


def _send_welcome(bot_inst: telebot.TeleBot, chat_id: int, user_id: int, username: str):
    """Show welcome message with persistent bottom buttons and inline start button."""
    sheets.register_user(user_id, username)
    welcome = sheets.get_setting("welcome_message", MSG.DEFAULT_WELCOME)
    bot_inst.send_message(
        chat_id,
        "📌 အောက်ပါ ခလုတ်များမှတဆင့် အလွယ်တကူ အသုံးပြုနိုင်ပါသည် 👇",
        reply_markup=_make_main_reply_keyboard(user_id),
    )
    bot_inst.send_message(chat_id, welcome, reply_markup=_make_start_keyboard())
    state.set_step(user_id, "idle")


def _format_stats_message(s: dict, label: str) -> str:
    by_method = s.get("by_method", {})
    lines = [
        f"📊 <b>{label}</b>",
        "─────────────────────",
        f"📋 လှူဒါန်း အရေအတွက် - {s['total_count']} ကြိမ်",
        f"💰 စုစုပေါင်း - {s['total_entered_ks']:,} Ks",
        "",
        f"<b>🏦 KBZPay</b>  - {by_method.get('KBZ', 0):,} Ks",
        f"<b>💜 WavePay</b> - {by_method.get('Wave', 0):,} Ks",
        f"<b>🟡 NUGPay</b>  - {by_method.get('NUG', 0):,} Ks",
    ]
    for extra_m, extra_amt in sorted(by_method.items()):
        if extra_m not in ("KBZ", "Wave", "NUG") and extra_amt:
            lines.append(f"<b>💳 {html.escape(str(extra_m))}</b> - {extra_amt:,} Ks")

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


def _send_certificate_for_user(
    chat_id: int,
    user: telebot.types.User,
    custom_name: str | None = None,
):
    """Look up the user's latest donation and send their personalized PDF certificate."""
    donation = sheets.get_latest_donation_by_user(user.id)
    if not donation:
        bot.send_message(chat_id, MSG.NO_CERTIFICATE)
        return

    wait_msg = bot.send_message(chat_id, MSG.CERTIFICATE_GENERATING)
    try:
        student_id = str(donation.get("Student ID", "")).strip()
        # Always prioritize student-entered amount over OCR SS amount (e.g. dual-student slips)
        amount = str(
            donation.get("Entered Amount (Ks)")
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
        )
        _safe_delete(chat_id, wait_msg.message_id)

        if not pdf_bytes:
            bot.send_message(chat_id, MSG.CERTIFICATE_FAILED)
            return

        doc_buf = io.BytesIO(pdf_bytes)
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", student_id) or str(user.id)
        doc_buf.name = f"Certificate_{safe_id}.pdf"
        bot.send_document(chat_id, doc_buf, caption=MSG.CERTIFICATE_CAPTION)
    except Exception as e:
        print(f"[cert] send certificate failed: {e}")
        _safe_delete(chat_id, wait_msg.message_id)
        bot.send_message(chat_id, MSG.CERTIFICATE_FAILED)


# ─── Moderation Management Helpers ───────────────────────────────────────────

def _mod_target_label(target_id: str) -> str:
    if target_id == "GLOBAL":
        return "🌐 All Chats (GLOBAL Default)"
    for c in sheets.get_monitored_chats():
        if str(c.get("Chat ID", "")) == target_id:
            return f"💬 {c.get('Title', target_id)} ({target_id})"
    return f"💬 Chat {target_id}"


def _build_admin_home_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    text = (
        "👨‍💼 <b>Admin Control Panel</b>\n"
        "─────────────────────\n"
        "အသုံးပြုလိုသော လုပ်ဆောင်ချက်ကို ခလုတ်နှိပ်၍ ရွေးချယ်ပါ 👇"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton("📊 စာရင်း (Stats)", callback_data="adm_stats"),
        telebot.types.InlineKeyboardButton("💳 အကောင့်များ", callback_data="adm_accounts"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("📢 Broadcast ပို့မည်", callback_data="adm_broadcast"),
        telebot.types.InlineKeyboardButton("📜 မှတ်တမ်းများ (Logs)", callback_data="adm_logs"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🛡️ ကျောင်းလုံခြုံရေး (Groups & Channels)", callback_data="mod_chats"),
        telebot.types.InlineKeyboardButton("➕ Group / Channel ထည့်မည်", callback_data="adm_add_chat"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("🚫 စကားလုံး စီမံခန့်ခွဲမှု (Keywords)", callback_data="adm_keywords"),
        telebot.types.InlineKeyboardButton("🧪 စာသား စမ်းသပ်မည်", callback_data="adm_test_mod"),
    )
    return text, kb


def _build_stats_text() -> str:
    daily = sheets.get_daily_stats()
    monthly = sheets.get_monthly_stats()
    if daily["total_count"] == 0 and monthly["total_count"] == 0:
        return MSG.NO_STATS
    return (
        _format_stats_message(daily, f"ယနေ့ ({daily['date']})")
        + "\n\n"
        + _format_stats_message(monthly, f"ဤလ ({monthly['month']})")
    )


def _build_accounts_text() -> str:
    accounts = sheets.get_all_accounts()
    if not accounts:
        return "📭 ငွေလွှဲ အကောင့် မရှိသေးပါ။"
    lines = ["💳 <b>ငွေလွှဲ အကောင့်များ</b>", "─────────────────────"]
    for a in accounts:
        active = "✅" if str(a.get("Active", "")).upper() in ("TRUE", "YES", "1") else "❌"
        cls = html.escape(str(a.get("Class", "")))
        parts = []
        for m in ("KBZ", "Wave", "NUG"):
            num = str(a.get(f"{m} Number", "")).strip()
            name = str(a.get(f"{m} Name", "")).strip()
            if num:
                parts.append(f"   • {m}: {html.escape(name)} | <code>{html.escape(num)}</code>")
        if not parts and a.get("Method"):
            parts.append(
                f"   • {html.escape(str(a.get('Method','')))}: "
                f"{html.escape(str(a.get('Account Name','')))} | "
                f"{html.escape(str(a.get('Account Number','')))}"
            )
        lines.append(f"{active} <b>{cls}</b>\n" + "\n".join(parts))
    return "\n".join(lines)


def _build_mod_logs_text() -> str:
    logs = sheets.get_recent_mod_logs(limit=10)
    if not logs:
        return "📭 No moderation violations recorded yet."
    lines = ["📜 <b>Recent Moderation Logs</b>", "─────────────────────"]
    for row in logs:
        lines.append(
            f"• <b>{html.escape(str(row.get('Category', '')))}</b> | "
            f"{html.escape(str(row.get('Chat Title', '')))} | "
            f"👤 {html.escape(str(row.get('Username', '')))}\n"
            f"  ⚡ {html.escape(str(row.get('Action', '')))} — {html.escape(str(row.get('Reason', '')))}"
        )
    return "\n".join(lines)


def _build_keywords_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    banned = sheets.get_custom_banned_words()
    allowed = sheets.get_custom_allowed_words()
    ban_preview = ", ".join(f"<code>{html.escape(w)}</code>" for w in banned) if banned else "<i>(None added)</i>"
    allow_preview = ", ".join(f"<code>{html.escape(w)}</code>" for w in allowed) if allowed else "<i>(None added)</i>"
    text = (
        "🚫 <b>Keyword & Whitelist Manager</b>\n"
        "─────────────────────\n"
        f"<b>Custom Blocked ({len(banned)}):</b>\n{ban_preview}\n\n"
        f"<b>Whitelisted ({len(allowed)}):</b>\n{allow_preview}\n\n"
        "💡 Built-in EN/MM/Zawgyi/Burglish filters are always active unless whitelisted."
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton("➕ Add Blocked Word", callback_data="kw_add_ban"),
        telebot.types.InlineKeyboardButton("➖ Remove Blocked", callback_data="kw_rm_ban_menu"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("➕ Add Whitelist Word", callback_data="kw_add_allow"),
        telebot.types.InlineKeyboardButton("➖ Remove Whitelist", callback_data="kw_rm_allow_menu"),
    )
    kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
    return text, kb


def _build_word_remove_view(kind: str) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    words = sheets.get_custom_banned_words() if kind == "ban" else sheets.get_custom_allowed_words()
    label = "Blocked" if kind == "ban" else "Whitelisted"
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    if not words:
        text = f"📭 No custom {label.lower()} words to remove."
    else:
        text = f"➖ <b>Tap a {label} word to remove:</b>"
        btns = [
            telebot.types.InlineKeyboardButton(
                f"🗑️ {w[:24]}",
                callback_data=f"kw_rm_{kind}:{idx}",
            )
            for idx, w in enumerate(words[:30])
        ]
        kb.add(*btns)
    kb.add(telebot.types.InlineKeyboardButton("⬅️ Back to Keywords", callback_data="adm_keywords"))
    return text, kb


def _build_add_chat_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    bot_uname = security.get_bot_username(bot) or "khantsschoolassistantbot"
    group_url = f"https://t.me/{bot_uname}?startgroup=guard&admin=delete_messages+restrict_members"
    channel_url = f"https://t.me/{bot_uname}?startchannel&admin=delete_messages+post_messages+edit_messages"
    text = (
        "➕ <b>Quick-Add Group or Channel</b>\n"
        "─────────────────────\n"
        "အောက်ပါ ခလုတ်ကို နှိပ်လိုက်ရုံဖြင့် Admin Permission များ (Delete + Restrict) အလိုအလျောက် ရွေးချယ်ပြီးသားဖြင့် Group/Channel ထဲသို့ တစ်ခါတည်း ထည့်သွင်းနိုင်ပါသည် 👇\n\n"
        "1️⃣ <b>Add to Group</b> — Group ရွေးပြီး တစ်ချက်နှိပ်ရုံဖြင့် Admin ခန့်ပြီးသား ဖြစ်မည်။\n"
        "2️⃣ <b>Add to Channel</b> — Channel ရွေးပြီး တစ်ချက်နှိပ်ရုံဖြင့် Admin ခန့်ပြီးသား ဖြစ်မည်။\n"
        "3️⃣ <b>Register Existing Chat</b> — Bot ထည့်ပြီးသား Group/Channel ကို ချက်ချင်း စာရင်းသွင်းရန်။"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        telebot.types.InlineKeyboardButton("➕ Add to Group (Auto-Admin)", url=group_url),
        telebot.types.InlineKeyboardButton("📢 Add to Channel (Auto-Admin)", url=channel_url),
        telebot.types.InlineKeyboardButton("🔗 Register Existing Chat (@username / Forward)", callback_data="adm_register_chat"),
        telebot.types.InlineKeyboardButton("🛡️ Protected Chats", callback_data="mod_chats"),
        telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"),
    )
    return text, kb


def _build_mod_chats_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    chats = sheets.get_monitored_chats()
    kb = telebot.types.InlineKeyboardMarkup(row_width=1)
    kb.add(telebot.types.InlineKeyboardButton("➕ Group / Channel ထည့်မည် (Quick Add)", callback_data="adm_add_chat"))
    kb.add(telebot.types.InlineKeyboardButton("🌐 GLOBAL Default (All Chats)", callback_data="mod_select:GLOBAL"))
    for c in chats:
        cid_str = str(c.get("Chat ID", "")).strip()
        title = str(c.get("Title", cid_str))[:35]
        ctype = str(c.get("Type", ""))
        icon = "📢" if ctype == "channel" else "💬"
        kb.add(telebot.types.InlineKeyboardButton(f"{icon} {title} ({cid_str})", callback_data=f"mod_select:{cid_str}"))
    kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
    text = (
        f"🛡️ <b>Protected Groups & Channels ({len(chats)})</b>\n"
        "─────────────────────\n"
        "စည်းမျဉ်း ပြင်ဆင်လိုသော Group/Channel (သို့) GLOBAL ကို ရွေးချယ်ပါ 👇"
    )
    return text, kb


def _build_mod_settings_view(target_id: str, show_back: bool = False) -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    cfg = sheets.get_chat_mod_settings(target_id)
    label = _mod_target_label(target_id)

    def _badge(v: bool) -> str:
        return "✅ ON" if v else "❌ OFF"

    mode_label = (
        "🔒 Strict Lockdown (No Media)" if cfg.get("media_lock")
        else ("📚 Homework Mode (PDFs & Clean Photos)" if cfg.get("homework_mode") else "🛡️ Standard K-12 Safe")
    )

    perm_line = ""
    if target_id != "GLOBAL" and target_id.lstrip("-").isdigit():
        try:
            perms = security.get_bot_chat_permissions(bot, int(target_id))
            if perms.get("ok"):
                if perms["is_admin"] and perms["can_delete_messages"]:
                    perm_line = "\n🤖 Bot Permissions: <b>✅ Admin + Can Delete</b>"
                elif perms["is_admin"]:
                    perm_line = "\n🤖 Bot Permissions: <b>⚠️ Admin (Missing Delete!)</b>"
                else:
                    perm_line = "\n🤖 Bot Permissions: <b>❌ Not Admin (Promote Bot!)</b>"
        except Exception:
            pass

    text = (
        f"🛡️ <b>K-12 Security Settings</b>\n"
        f"📌 Target: <b>{html.escape(label)}</b>\n"
        f"🎛️ Profile: <b>{mode_label}</b>{perm_line}\n"
        f"─────────────────────\n"
        f"🔗 Admin-Only Links: <b>{_badge(cfg['links_admin_only'])}</b>\n"
        f"🗣️ Harassment Proof (EN+MM): <b>{_badge(cfg['harassment_proof'])}</b>\n"
        f"🔞 Nude-Proof Media: <b>{_badge(cfg['nude_proof'])}</b>\n"
        f"📚 Homework Mode (Allow PDFs/HW): <b>{_badge(cfg.get('homework_mode', False))}</b>\n"
        f"🔒 Strict Media Lock (No Media): <b>{_badge(cfg['media_lock'])}</b>\n"
        f"📢 Warn in Group Chat: <b>{_badge(cfg['warn_in_chat'])}</b>\n"
        f"🔇 Auto-Mute Strikes: <b>{cfg['auto_mute_strikes'] or 'OFF'}</b>"
    )

    kb = telebot.types.InlineKeyboardMarkup(row_width=3)
    kb.add(
        telebot.types.InlineKeyboardButton("🛡️ Standard", callback_data=f"mod_preset:{target_id}:standard"),
        telebot.types.InlineKeyboardButton("📚 Homework", callback_data=f"mod_preset:{target_id}:homework"),
        telebot.types.InlineKeyboardButton("🔒 Lockdown", callback_data=f"mod_preset:{target_id}:lockdown"),
    )
    kb.row_width = 1
    kb.add(
        telebot.types.InlineKeyboardButton(
            f"🔗 Admin-Only Links: {_badge(cfg['links_admin_only'])}",
            callback_data=f"mod_toggle:{target_id}:links_admin_only",
        ),
        telebot.types.InlineKeyboardButton(
            f"🗣️ Harassment Proof (EN+MM): {_badge(cfg['harassment_proof'])}",
            callback_data=f"mod_toggle:{target_id}:harassment_proof",
        ),
        telebot.types.InlineKeyboardButton(
            f"🔞 Nude-Proof Media: {_badge(cfg['nude_proof'])}",
            callback_data=f"mod_toggle:{target_id}:nude_proof",
        ),
        telebot.types.InlineKeyboardButton(
            f"📚 Homework Mode (PDFs & Clean Photos): {_badge(cfg.get('homework_mode', False))}",
            callback_data=f"mod_toggle:{target_id}:homework_mode",
        ),
        telebot.types.InlineKeyboardButton(
            f"🔒 Strict Media Lock (No Media): {_badge(cfg['media_lock'])}",
            callback_data=f"mod_toggle:{target_id}:media_lock",
        ),
        telebot.types.InlineKeyboardButton(
            f"📢 Warn in Chat: {_badge(cfg['warn_in_chat'])}",
            callback_data=f"mod_toggle:{target_id}:warn_in_chat",
        ),
        telebot.types.InlineKeyboardButton(
            f"🔇 Auto-Mute Strikes: {cfg['auto_mute_strikes'] or 'OFF'} (Tap to cycle)",
            callback_data=f"mod_strikes:{target_id}",
        ),
    )
    if show_back:
        kb.add(
            telebot.types.InlineKeyboardButton("⬅️ All Chats", callback_data="mod_chats"),
            telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"),
        )
    return text, kb


def _handle_mod_status(chat_id: int):
    chats = sheets.get_monitored_chats()
    global_cfg = sheets.get_chat_mod_settings("GLOBAL")
    lines = [
        "🛡️ <b>K-12 School Security Status</b>",
        "─────────────────────",
        f"🌐 <b>GLOBAL Default</b>: Links={'AdminOnly' if global_cfg['links_admin_only'] else 'Open'} | "
        f"Harassment={'ON' if global_cfg['harassment_proof'] else 'OFF'} | "
        f"NudeProof={'ON' if global_cfg['nude_proof'] else 'OFF'} | "
        f"MediaLock={'ON' if global_cfg['media_lock'] else 'OFF'}",
        "",
    ]
    if not chats:
        lines.append("📭 No monitored groups/channels recorded yet. Add the bot as Admin to your school groups & channels and any message will register them automatically.")
    else:
        lines.append(f"<b>📡 Protected Chats ({len(chats)})</b>")
        for c in chats:
            cid_str = str(c.get("Chat ID", "")).strip()
            title = html.escape(str(c.get("Title", cid_str)))
            ctype = html.escape(str(c.get("Type", "")))
            status = str(c.get("Status", "active"))
            perm_note = ""
            try:
                perms = security.get_bot_chat_permissions(bot, int(cid_str))
                if perms.get("ok"):
                    if perms["is_admin"] and perms["can_delete_messages"]:
                        perm_note = "✅ Admin + Can Delete"
                    elif perms["is_admin"]:
                        perm_note = "⚠️ Admin (Missing Delete Permission!)"
                    else:
                        perm_note = "❌ Not Admin (Cannot Delete Messages!)"
            except Exception:
                pass
            lines.append(f"• <b>{title}</b> [<code>{cid_str}</code>, {ctype}, {status}]\n  {perm_note}")

    lines.append("\n💡 Use /mod_settings to configure rules per chat or globally.")
    bot.send_message(chat_id, "\n".join(lines), parse_mode="HTML")


def _handle_mod_settings(message: telebot.types.Message):
    chat_id = message.chat.id
    parts = (message.text or "").split(maxsplit=1)

    if len(parts) > 1:
        target_id = parts[1].strip()
        text, kb = _build_mod_settings_view(target_id, show_back=(message.chat.type == "private"))
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        return

    if message.chat.type in ("group", "supergroup"):
        text, kb = _build_mod_settings_view(str(chat_id), show_back=False)
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        return

    # Private admin DM: show selector for GLOBAL + all monitored chats
    text, kb = _build_mod_chats_view()
    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)


def _handle_banword(message: telebot.types.Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(message.chat.id, "Usage: /banword <word_or_phrase>")
        return
    word = parts[1].strip()
    ok, words = sheets.add_custom_banned_word(word)
    if ok:
        bot.send_message(
            message.chat.id,
            f"✅ Added banned term: <code>{html.escape(word)}</code>\nTotal custom terms: {len(words)}",
            parse_mode="HTML",
        )
    else:
        bot.send_message(message.chat.id, "❌ Could not save banned word.")


def _handle_unbanword(message: telebot.types.Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(message.chat.id, "Usage: /unbanword <word_or_phrase>")
        return
    word = parts[1].strip()
    ok, words = sheets.remove_custom_banned_word(word)
    if ok:
        bot.send_message(
            message.chat.id,
            f"✅ Removed banned term: <code>{html.escape(word)}</code>\nRemaining custom terms: {len(words)}",
            parse_mode="HTML",
        )
    else:
        bot.send_message(message.chat.id, f"⚠️ Term not found: <code>{html.escape(word)}</code>", parse_mode="HTML")


def _handle_banwords_list(chat_id: int):
    words = sheets.get_custom_banned_words()
    if not words:
        bot.send_message(chat_id, "📭 No custom banned words added yet.\n(Built-in EN/MM harassment & NSFW filters are always active.)")
        return
    formatted = "\n".join(f"• <code>{html.escape(w)}</code>" for w in words)
    bot.send_message(chat_id, f"🚫 <b>Custom Banned Words ({len(words)})</b>\n{formatted}", parse_mode="HTML")


def _handle_allowword(message: telebot.types.Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(message.chat.id, "Usage: /allowword <word_or_phrase>")
        return
    word = parts[1].strip()
    ok, words = sheets.add_custom_allowed_word(word)
    if ok:
        bot.send_message(
            message.chat.id,
            f"✅ Whitelisted term: <code>{html.escape(word)}</code>\nTotal whitelisted terms: {len(words)}",
            parse_mode="HTML",
        )
    else:
        bot.send_message(message.chat.id, "❌ Could not save whitelist word.")


def _handle_unallowword(message: telebot.types.Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(message.chat.id, "Usage: /unallowword <word_or_phrase>")
        return
    word = parts[1].strip()
    ok, words = sheets.remove_custom_allowed_word(word)
    if ok:
        bot.send_message(
            message.chat.id,
            f"✅ Removed whitelist term: <code>{html.escape(word)}</code>\nRemaining whitelisted terms: {len(words)}",
            parse_mode="HTML",
        )
    else:
        bot.send_message(message.chat.id, f"⚠️ Whitelist term not found: <code>{html.escape(word)}</code>", parse_mode="HTML")


def _handle_allowwords_list(chat_id: int):
    words = sheets.get_custom_allowed_words()
    if not words:
        bot.send_message(chat_id, "📭 No whitelisted words added yet.")
        return
    formatted = "\n".join(f"• <code>{html.escape(w)}</code>" for w in words)
    bot.send_message(chat_id, f"✅ <b>Whitelisted Words ({len(words)})</b>\n{formatted}", parse_mode="HTML")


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

    if target_uid is None or message.chat.type == "private" and len(parts) < 3:
        bot.send_message(
            message.chat.id,
            "Usage in group: reply to user with /unmute or /unmute <user_id>\nUsage in DM: /unmute <user_id> <chat_id>",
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
        bot.send_message(message.chat.id, f"✅ Unmuted user <code>{target_uid}</code> in <code>{target_chat}</code>.", parse_mode="HTML")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Failed to unmute: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


def _handle_test_mod(message: telebot.types.Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(message.chat.id, "Usage: /test_mod <sample text in EN or MM>")
        return
    sample = parts[1].strip()
    has_link, link_detail = moderation.detect_links_in_text(sample)
    custom_words = sheets.get_custom_banned_words()
    allowed_words = sheets.get_custom_allowed_words()
    has_viol, cat, reason = moderation.detect_violating_text(
        sample, custom_words=custom_words, allowed_words=allowed_words, use_cloud_ai=False
    )

    bot.send_message(
        message.chat.id,
        f"🧪 <b>Moderation Test Result</b>\n"
        f"🔗 Link detected: <b>{'YES' if has_link else 'NO'}</b> {html.escape(link_detail)}\n"
        f"🛡️ Violation detected: <b>{'YES' if has_viol else 'NO'}</b> {html.escape(f'[{cat}] {reason}' if has_viol else '')}",
        parse_mode="HTML",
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
        perm_warn = "\n⚠️ <b>Action Needed:</b> Give the bot <b>Delete Messages</b> admin permission so it can remove links/harassment/NSFW!"
    notice = (
        f"🛡️ <b>K-12 Guard Activated!</b>\n"
        f"💬 Chat: <b>{html.escape(title)}</b> (<code>{chat.id}</code>, {ctype})\n"
        f"📌 Status: <code>{new_status}</code> | "
        f"Delete: <b>{'✅' if can_del else '❌'}</b> | "
        f"Restrict: <b>{'✅' if can_res else '❌'}</b>"
        f"{perm_warn}\n\n"
        f"👇 <b>Choose protection profile for this chat:</b>"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=3)
    kb.add(
        telebot.types.InlineKeyboardButton("🛡️ Standard", callback_data=f"mod_preset:{chat.id}:standard"),
        telebot.types.InlineKeyboardButton("📚 Homework", callback_data=f"mod_preset:{chat.id}:homework"),
        telebot.types.InlineKeyboardButton("🔒 Lockdown", callback_data=f"mod_preset:{chat.id}:lockdown"),
    )
    kb.row_width = 1
    kb.add(telebot.types.InlineKeyboardButton("⚙️ Full Settings", callback_data=f"mod_select:{chat.id}"))

    recipients = set(config.ADMIN_IDS)
    adder_uid = getattr(getattr(event, "from_user", None), "id", None)
    if adder_uid and security.is_admin(adder_uid):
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
      2. If clean and it's an admin command, execute admin management action.
      3. Otherwise remain silent (never spam donation prompts into group chats).
    """
    eval_res = moderation.evaluate_message(bot, message)
    if eval_res["violating"]:
        moderation.enforce_moderation(bot, message, eval_res)
        return

    text = (getattr(message, "text", None) or "").strip()
    if not text.startswith("/"):
        return

    cmd = text.split()[0].split("@")[0].lower()
    if cmd not in (
        "/admin", "/mod_status", "/mod_settings",
        "/banword", "/unbanword", "/banwords",
        "/allowword", "/unallowword", "/allowwords",
        "/mod_logs", "/unmute", "/test_mod",
    ):
        return

    if not eval_res.get("sender_is_admin"):
        return

    if cmd == "/admin":
        bot.send_message(message.chat.id, MSG.ADMIN_MENU, parse_mode="HTML")
    elif cmd == "/mod_status":
        _handle_mod_status(message.chat.id)
    elif cmd == "/mod_settings":
        _handle_mod_settings(message)
    elif cmd == "/banword":
        _handle_banword(message)
    elif cmd == "/unbanword":
        _handle_unbanword(message)
    elif cmd == "/banwords":
        _handle_banwords_list(message.chat.id)
    elif cmd == "/allowword":
        _handle_allowword(message)
    elif cmd == "/unallowword":
        _handle_unallowword(message)
    elif cmd == "/allowwords":
        _handle_allowwords_list(message.chat.id)
    elif cmd == "/mod_logs":
        _handle_mod_logs(message.chat.id)
    elif cmd == "/unmute":
        _handle_unmute(message)
    elif cmd == "/test_mod":
        _handle_test_mod(message)


# ─── Private Chat Commands ────────────────────────────────────────────────────

@bot.message_handler(chat_types=["private"], commands=["start"])
def cmd_start(message: telebot.types.Message):
    user_id  = message.from_user.id
    chat_id  = message.chat.id
    username = message.from_user.username or message.from_user.first_name or str(user_id)

    if not security.is_member_of_allowed_chat(bot, user_id):
        bot.send_message(chat_id, MSG.NOT_MEMBER)
        return

    state.reset(user_id)
    _send_welcome(bot, chat_id, user_id, username)


@bot.message_handler(chat_types=["private"], commands=["cancel"])
def cmd_cancel(message: telebot.types.Message):
    state.reset(message.from_user.id)
    bot.send_message(
        message.chat.id,
        MSG.CANCEL_MSG,
        reply_markup=_make_main_reply_keyboard(message.from_user.id),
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
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    text, kb = _build_admin_home_view()
    bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["stats"])
def cmd_stats(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    bot.send_message(message.chat.id, _build_stats_text(), parse_mode="HTML")


@bot.message_handler(chat_types=["private"], commands=["accounts"])
def cmd_accounts(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    bot.send_message(message.chat.id, _build_accounts_text(), parse_mode="HTML")


@bot.message_handler(chat_types=["private"], commands=["broadcast"])
def cmd_broadcast(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    state.set_step(message.from_user.id, "admin_broadcast")
    bot.send_message(message.chat.id, MSG.BROADCAST_PROMPT)


@bot.message_handler(chat_types=["private"], commands=["mod_status"])
def cmd_mod_status(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_mod_status(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["mod_settings"])
def cmd_mod_settings(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_mod_settings(message)


@bot.message_handler(chat_types=["private"], commands=["banword"])
def cmd_banword(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_banword(message)


@bot.message_handler(chat_types=["private"], commands=["unbanword"])
def cmd_unbanword(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_unbanword(message)


@bot.message_handler(chat_types=["private"], commands=["banwords"])
def cmd_banwords(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_banwords_list(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["allowword"])
def cmd_allowword(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_allowword(message)


@bot.message_handler(chat_types=["private"], commands=["unallowword"])
def cmd_unallowword(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_unallowword(message)


@bot.message_handler(chat_types=["private"], commands=["allowwords"])
def cmd_allowwords(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_allowwords_list(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["mod_logs"])
def cmd_mod_logs(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_mod_logs(message.chat.id)


@bot.message_handler(chat_types=["private"], commands=["unmute"])
def cmd_unmute(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_unmute(message)


@bot.message_handler(chat_types=["private"], commands=["test_mod"])
def cmd_test_mod(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_test_mod(message)


# ─── Inline keyboard callbacks ────────────────────────────────────────────────

@bot.callback_query_handler(func=lambda c: True)
def handle_callback(call: telebot.types.CallbackQuery):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    msg_id  = call.message.message_id
    data    = call.data or ""

    _safe_answer_callback(call.id)

    # ── Admin Panel Home & Button Navigation ──────────────────────────────────
    if data == "adm_home":
        if not security.is_admin(user_id):
            return
        state.reset(user_id)
        text, kb = _build_admin_home_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_cancel_input":
        if not security.is_admin(user_id):
            return
        state.reset(user_id)
        text, kb = _build_admin_home_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_stats":
        if not security.is_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
        bot.edit_message_text(_build_stats_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_accounts":
        if not security.is_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
        bot.edit_message_text(_build_accounts_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_logs":
        if not security.is_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
        bot.edit_message_text(_build_mod_logs_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_broadcast":
        if not security.is_admin(user_id):
            return
        state.set_step(user_id, "admin_broadcast")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(chat_id, MSG.BROADCAST_PROMPT, reply_markup=kb)
        return

    if data == "adm_test_mod":
        if not security.is_admin(user_id):
            return
        state.set_step(user_id, "admin_test_mod")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "🧪 စစ်ဆေးစမ်းသပ်လိုသော စာသား (English / Burmese) ကို ရိုက်ထည့်ပေးပို့ပါ 👇",
            reply_markup=kb,
        )
        return

    if data == "adm_add_chat":
        if not security.is_admin(user_id):
            return
        text, kb = _build_add_chat_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_register_chat":
        if not security.is_admin(user_id):
            return
        state.set_step(user_id, "admin_register_chat")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "🔗 Bot ထည့်သွင်းပြီးသား Channel/Group ကို ချက်ချင်း စာရင်းသွင်းရန်:\n\n"
            "• ထို Channel/Group မှ Post တစ်ခုကို <b>Forward</b> လုပ်ပို့ပါ (သို့)\n"
            "• <code>@channelusername</code> (သို့) <code>-100...</code> Chat ID ရိုက်ထည့်ပါ 👇",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if data == "adm_keywords":
        if not security.is_admin(user_id):
            return
        text, kb = _build_keywords_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "kw_add_ban":
        if not security.is_admin(user_id):
            return
        state.set_step(user_id, "admin_add_banword")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "🚫 ပိတ်ပင်လိုသော စကားလုံး သို့မဟုတ် စကားစု (English / Burmese) ကို ရိုက်ထည့်ပါ 👇",
            reply_markup=kb,
        )
        return

    if data == "kw_add_allow":
        if not security.is_admin(user_id):
            return
        state.set_step(user_id, "admin_add_allowword")
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="adm_cancel_input"))
        bot.send_message(
            chat_id,
            "✅ ခြွင်းချက် (Whitelist) ထည့်လိုသော စကားလုံးကို ရိုက်ထည့်ပါ 👇",
            reply_markup=kb,
        )
        return

    if data == "kw_rm_ban_menu":
        if not security.is_admin(user_id):
            return
        text, kb = _build_word_remove_view("ban")
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "kw_rm_allow_menu":
        if not security.is_admin(user_id):
            return
        text, kb = _build_word_remove_view("allow")
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("kw_rm_ban:") or data.startswith("kw_rm_allow:"):
        if not security.is_admin(user_id):
            return
        prefix, idx_str = data.split(":", 1)
        kind = "ban" if prefix == "kw_rm_ban" else "allow"
        if idx_str.isdigit():
            idx = int(idx_str)
            words = sheets.get_custom_banned_words() if kind == "ban" else sheets.get_custom_allowed_words()
            if 0 <= idx < len(words):
                target_w = words[idx]
                if kind == "ban":
                    sheets.remove_custom_banned_word(target_w)
                else:
                    sheets.remove_custom_allowed_word(target_w)
        text, kb = _build_keywords_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    # ── Moderation settings dashboard callbacks ───────────────────────────────
    if data == "mod_chats":
        if not security.is_admin(user_id):
            return
        text, kb = _build_mod_chats_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("mod_select:"):
        target_id = data.split(":", 1)[1]
        if not security.is_admin(user_id):
            return
        text, kb = _build_mod_settings_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("mod_preset:"):
        _, target_id, preset = data.split(":", 2)
        if not (security.is_admin(user_id) or (target_id.lstrip("-").isdigit() and security.is_chat_admin(bot, int(target_id), user_id=user_id))):
            return
        if preset == "homework":
            sheets.update_chat_mod_settings(
                target_id,
                links_admin_only=True,
                harassment_proof=True,
                nude_proof=True,
                homework_mode=True,
                media_lock=False,
            )
        elif preset == "lockdown":
            sheets.update_chat_mod_settings(
                target_id,
                links_admin_only=True,
                harassment_proof=True,
                nude_proof=True,
                homework_mode=False,
                media_lock=True,
            )
        else:  # standard
            sheets.update_chat_mod_settings(
                target_id,
                links_admin_only=True,
                harassment_proof=True,
                nude_proof=True,
                homework_mode=False,
                media_lock=False,
            )
        text, kb = _build_mod_settings_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("mod_toggle:"):
        _, target_id, field = data.split(":", 2)
        if not (security.is_admin(user_id) or (target_id.lstrip("-").isdigit() and security.is_chat_admin(bot, int(target_id), user_id=user_id))):
            return
        if field not in ("links_admin_only", "harassment_proof", "nude_proof", "homework_mode", "media_lock", "warn_in_chat"):
            return
        curr = sheets.get_chat_mod_settings(target_id)
        new_val = not bool(curr.get(field))
        extra = {}
        # Enabling homework_mode automatically unlocks media_lock; enabling media_lock turns off homework_mode
        if field == "homework_mode" and new_val:
            extra["media_lock"] = False
        elif field == "media_lock" and new_val:
            extra["homework_mode"] = False
        sheets.update_chat_mod_settings(target_id, **{field: new_val, **extra})
        text, kb = _build_mod_settings_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("mod_strikes:"):
        target_id = data.split(":", 1)[1]
        if not (security.is_admin(user_id) or (target_id.lstrip("-").isdigit() and security.is_chat_admin(bot, int(target_id), user_id=user_id))):
            return
        curr = sheets.get_chat_mod_settings(target_id)
        cycle = [0, 1, 3, 5]
        cur_val = int(curr.get("auto_mute_strikes", 3))
        nxt = cycle[(cycle.index(cur_val) + 1) % len(cycle)] if cur_val in cycle else 3
        sheets.update_chat_mod_settings(target_id, auto_mute_strikes=nxt)
        text, kb = _build_mod_settings_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    # ── Certificate callbacks ─────────────────────────────────────────────────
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
        state.set_step(user_id, "waiting_cert_name")
        bot.send_message(chat_id, MSG.ASK_CERT_NAME)
        return

    # ── begin (after welcome) ─────────────────────────────────────────────────
    if data == "begin":
        state.set_step(user_id, "waiting_student_id")
        bot.send_message(chat_id, MSG.ASK_STUDENT_ID)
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
                f"⚠️ <b>{html.escape(class_name)}</b> အတွက် ငွေလွှဲ အကောင့် မရှိသေးပါ။\nAdmin ထံ ဆက်သွယ်ပါ။",
                parse_mode="HTML",
            )
            state.reset(user_id)
            return

        state.set_step(user_id, "waiting_method")
        bot.send_message(
            chat_id,
            f"📚 တန်း - <b>{html.escape(class_name)}</b>\n\n{MSG.CHOOSE_METHOD}",
            parse_mode="HTML",
            reply_markup=_make_method_keyboard(methods),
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

        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))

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

    # ── Persistent Bottom Reply-Keyboard Button Actions (work from any step!) ──
    if text in (MSG.BTN_CANCEL, "/cancel"):
        state.reset(user_id)
        bot.send_message(
            chat_id,
            MSG.CANCEL_MSG,
            reply_markup=_make_main_reply_keyboard(user_id),
        )
        return

    if text == MSG.BTN_DONATE:
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        state.reset(user_id)
        username = message.from_user.username or message.from_user.first_name or str(user_id)
        _send_welcome(bot, chat_id, user_id, username)
        return

    if text == MSG.BTN_CERT_MENU:
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        state.reset(user_id)
        donation = sheets.get_latest_donation_by_user(user_id)
        if not donation:
            bot.send_message(chat_id, MSG.NO_CERTIFICATE, reply_markup=_make_main_reply_keyboard(user_id))
            return
        bot.send_message(
            chat_id,
            f"🎓 <b>လှူဒါန်းမှု လက်မှတ် ထုတ်ယူရန်</b>\n"
            f"အသုံးပြုမည့် ပုံစံကို ရွေးချယ်ပါ (Default: <b>{html.escape(_display_name(message.from_user))}</b>):",
            parse_mode="HTML",
            reply_markup=_make_certificate_keyboard(),
        )
        return

    if text == MSG.BTN_ADMIN_PANEL:
        if not security.is_admin(user_id):
            bot.send_message(chat_id, MSG.NOT_ADMIN)
            return
        state.reset(user_id)
        p_text, p_kb = _build_admin_home_view()
        bot.send_message(chat_id, p_text, parse_mode="HTML", reply_markup=p_kb)
        return

    step = state.get_step(user_id)

    # ── Admin broadcast input ─────────────────────────────────────────────────
    if step == "admin_broadcast" and security.is_admin(user_id):
        sent, failed = broadcast.broadcast_message(bot, text)
        state.reset(user_id)
        bot.send_message(
            chat_id,
            MSG.BROADCAST_SENT.format(count=sent) +
            (f"\n⚠️ {failed} ဦးထံ ပေးပို့မရပါ" if failed else ""),
            reply_markup=_make_main_reply_keyboard(user_id),
        )
        return

    # ── Admin button-driven add blocked / whitelist / test inputs ─────────────
    if step == "admin_add_banword" and security.is_admin(user_id):
        ok, _words = sheets.add_custom_banned_word(text)
        state.reset(user_id)
        status_line = f"✅ Added blocked word: <code>{html.escape(text)}</code>\n\n" if ok else "❌ Failed to save.\n\n"
        kw_text, kw_kb = _build_keywords_view()
        bot.send_message(chat_id, status_line + kw_text, parse_mode="HTML", reply_markup=kw_kb)
        return

    if step == "admin_add_allowword" and security.is_admin(user_id):
        ok, _words = sheets.add_custom_allowed_word(text)
        state.reset(user_id)
        status_line = f"✅ Added whitelist word: <code>{html.escape(text)}</code>\n\n" if ok else "❌ Failed to save.\n\n"
        kw_text, kw_kb = _build_keywords_view()
        bot.send_message(chat_id, status_line + kw_text, parse_mode="HTML", reply_markup=kw_kb)
        return

    if step == "admin_test_mod" and security.is_admin(user_id):
        state.reset(user_id)
        has_link, link_detail = moderation.detect_links_in_text(text)
        has_viol, cat, reason = moderation.detect_violating_text(
            text,
            custom_words=sheets.get_custom_banned_words(),
            allowed_words=sheets.get_custom_allowed_words(),
            use_cloud_ai=False,
        )
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin Home", callback_data="adm_home"))
        bot.send_message(
            chat_id,
            f"🧪 <b>Moderation Test Result</b>\n"
            f"🔗 Link detected: <b>{'YES' if has_link else 'NO'}</b> {html.escape(link_detail)}\n"
            f"🛡️ Violation detected: <b>{'YES' if has_viol else 'NO'}</b> {html.escape(f'[{cat}] {reason}' if has_viol else '')}",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if step == "admin_register_chat" and security.is_admin(user_id):
        state.reset(user_id)
        fwd_chat = getattr(message, "forward_from_chat", None)
        if not fwd_chat and getattr(message, "forward_origin", None):
            fwd_chat = getattr(message.forward_origin, "chat", None)

        chat_ref: int | str = fwd_chat.id if fwd_chat else text.strip()
        if isinstance(chat_ref, str) and chat_ref.lstrip("-").isdigit():
            chat_ref = int(chat_ref)

        try:
            chat_obj = bot.get_chat(chat_ref)
            title = getattr(chat_obj, "title", None) or str(chat_obj.id)
            ctype = getattr(chat_obj, "type", "group")
            sheets.register_monitored_chat(chat_obj.id, title, ctype, "active")
            s_text, s_kb = _build_mod_settings_view(str(chat_obj.id), show_back=True)
            bot.send_message(
                chat_id,
                f"✅ Registered: <b>{html.escape(title)}</b>\n\n{s_text}",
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
        return

    # ── Custom certificate name input ─────────────────────────────────────────
    if step == "waiting_cert_name":
        state.reset(user_id)
        _send_certificate_for_user(chat_id, message.from_user, custom_name=text)
        return

    # ── Student ID input ──────────────────────────────────────────────────────
    if step == "waiting_student_id":
        normalized = _normalize_student_id(text)
        if len(normalized) < 3:
            bot.send_message(chat_id, MSG.INVALID_STUDENT_ID)
            return
        state.update_data(user_id, student_id=normalized)
        state.set_step(user_id, "waiting_class")

        classes = sheets.get_all_classes()
        if not classes:
            classes = [f"Grade {i}" for i in range(1, 13)]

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
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        bot.send_message(
            chat_id,
            "အောက်ပါ ခလုတ်များမှတဆင့် ရွေးချယ်အသုံးပြုနိုင်ပါသည် 👇",
            reply_markup=_make_main_reply_keyboard(user_id),
        )
    else:
        bot.send_message(chat_id, "⚠️ ကျေးဇူးပြု၍ မှန်ကန်သော အချက်အလက် ပေးပို့ပါ သို့မဟုတ် ❌ ပယ်ဖျက်မည် ခလုတ်နှိပ်ပါ")


# ─── Private Photo handler (donation screenshot) ──────────────────────────────

@bot.message_handler(chat_types=["private"], content_types=["photo"])
def handle_photo(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    step    = state.get_step(user_id)

    if step != "waiting_screenshot":
        bot.send_message(chat_id, "⚠️ ယခု Screenshot မလိုအပ်သေးပါ။ /start နှိပ်ပြီး ပြန်စပါ")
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

        # ── OCR extraction ────────────────────────────────────────────────────
        extracted = extract_payment_info(image_bytes)

        if "error" in extracted:
            err_detail = extracted.get("error", "unknown")
            print(f"[handler] OCR extraction error: {err_detail}")
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(
                chat_id,
                f"{MSG.EXTRACTION_FAILED}\n<code>{html.escape(err_detail[:200])}</code>",
                parse_mode="HTML",
            )
            state.set_step(user_id, "waiting_screenshot")
            return

        # ── Status check ───────────────────────────────────────────────────────
        if extracted.get("status") != "Success":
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

        # ── Account verification ───────────────────────────────────────────────
        to_account = extracted.get("to_account", "")
        if not _accounts_match(account_number, extracted):
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, MSG.WRONG_ACCOUNT.format(
                expected=account_number,
                found=to_account or "-",
            ))
            state.set_step(user_id, "waiting_screenshot")
            return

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
        )

        if not saved:
            _safe_delete(chat_id, processing_msg.message_id)
            bot.send_message(chat_id, "❌ မှတ်တမ်း တင်မရပါ။ ထပ်မံကြိုးစားပါ။")
            state.set_step(user_id, "waiting_screenshot")
            return

        _safe_delete(chat_id, processing_msg.message_id)

        if not ss_amount or not tx_id:
            raw_text = extracted.get("raw_text", "No raw text")
            bot.send_message(
                chat_id,
                f"⚠️ OCR ဖတ်ရှုပြီးသော်လည်း အချက်အလက်အချို့ မပြည့်စုံပါ:\n\n<pre>{html.escape(raw_text[:800])}</pre>",
                parse_mode="HTML",
            )

        state.record_submission(user_id)
        state.reset(user_id)

        # ── Build thank-you message + Certificate button ───────────────────────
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

        bot.send_message(chat_id, thank_you, reply_markup=_make_certificate_keyboard())

        if ss_amount and entered_amount and str(ss_amount).strip() != str(entered_amount).strip():
            bot.send_message(chat_id, MSG.AMOUNT_NOTE)

    except Exception as e:
        print(f"[webhook] handle_photo error: {e}")
        _safe_delete(chat_id, processing_msg.message_id)
        bot.send_message(chat_id, "❌ အမှားတစ်ခု ဖြစ်ပွားသည်။ ထပ်မံကြိုးစားပါ။")
        state.set_step(user_id, "waiting_screenshot")


# ─── Vercel HTTP Handler ───────────────────────────────────────────────────────

class handler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass  # suppress noisy access logs

    def _send(self, status: int, body: str):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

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

        if "setup" in path:
            try:
                sheets.setup_sheets()
                self._send(200, json.dumps({"ok": True, "msg": "Sheets setup complete"}))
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


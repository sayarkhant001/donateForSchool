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


def _make_start_keyboard(user_id: int | None = None) -> telebot.types.InlineKeyboardMarkup:
    """Inline action buttons attached directly to the welcome message (no bottom reply keyboard)."""
    kb = telebot.types.InlineKeyboardMarkup()
    kb.row(
        telebot.types.InlineKeyboardButton(MSG.START_BUTTON, callback_data="begin"),
        telebot.types.InlineKeyboardButton(MSG.CERT_BUTTON, callback_data="cert_menu"),
    )
    if user_id is not None and security.is_admin(user_id):
        kb.row(
            telebot.types.InlineKeyboardButton(
                "👨‍💼 Admin ထိန်းချုပ်ခန်းမ",
                callback_data="adm_home_open",
            )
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
    """Clear any cached bottom reply keyboard and show welcome message with inline buttons."""
    sheets.register_user(user_id, username)
    welcome = sheets.get_setting("welcome_message", MSG.DEFAULT_WELCOME)
    bot_inst.send_message(
        chat_id,
        "👋 မင်္ဂလာပါ!",
        reply_markup=telebot.types.ReplyKeyboardRemove(),
    )
    bot_inst.send_message(chat_id, welcome, reply_markup=_make_start_keyboard(user_id))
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


# ─── Admin & Category Helpers (Burmese UI) ───────────────────────────────────

_BC_TARGET_LABELS = {
    "ALL_CHATS": "📢 Group/Channel အားလုံး",
    "Primary": "🧒 မူလတန်း (Primary)",
    "Middle": "📘 အလယ်တန်း (Middle)",
    "High": "🎓 အထက်တန်း (High)",
    "Schoolwide": "🏫 တစ်ကျောင်းလုံး (Schoolwide)",
    "Teachers": "👩‍🏫 ဆရာ/ဆရာမများ (Teachers)",
    "USERS": "👤 Bot DM အသုံးပြုသူအားလုံး",
    "EVERYONE": "🌟 အားလုံး (Chats + Bot DM Users)",
}


def _category_label(cat: str) -> str:
    return MSG.CATEGORY_LABELS.get(cat, "⚪ အမျိုးအစား မသတ်မှတ်ရသေး")


def _build_admin_home_view() -> tuple[str, telebot.types.InlineKeyboardMarkup]:
    text = (
        "👨‍💼 <b>Admin ထိန်းချုပ်ခန်းမ</b>\n"
        "─────────────────────\n"
        "အသုံးပြုလိုသော လုပ်ဆောင်ချက်ကို ခလုတ်နှိပ်၍ ရွေးချယ်ပါ 👇"
    )
    kb = telebot.types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        telebot.types.InlineKeyboardButton("📊 စာရင်းအင်း", callback_data="adm_stats"),
        telebot.types.InlineKeyboardButton("💳 ငွေလွှဲအကောင့်များ", callback_data="adm_accounts"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("📢 Broadcast ပို့မည်", callback_data="adm_broadcast"),
        telebot.types.InlineKeyboardButton("📜 စည်းကမ်းမှတ်တမ်း", callback_data="adm_logs"),
    )
    kb.add(
        telebot.types.InlineKeyboardButton("📂 Group / Channel များ", callback_data="mod_chats"),
        telebot.types.InlineKeyboardButton("➕ Group / Channel ထည့်မည်", callback_data="adm_add_chat"),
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
        telebot.types.InlineKeyboardButton(f"👩‍🏫 ဆရာ/ဆရာမများ ({counts['Teachers']})", callback_data="bc_target:Teachers"),
        telebot.types.InlineKeyboardButton("👤 Bot DM သုံးသူများ", callback_data="bc_target:USERS"),
    )
    kb.add(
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
    )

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
    text, kb = _build_broadcast_target_view()
    bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)


@bot.message_handler(chat_types=["private"], commands=["mod_status"])
def cmd_mod_status(message: telebot.types.Message):
    if not security.is_admin(message.from_user.id):
        bot.send_message(message.chat.id, MSG.NOT_ADMIN)
        return
    _handle_mod_status(message.chat.id)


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


# ─── Inline keyboard callbacks ────────────────────────────────────────────────

@bot.callback_query_handler(func=lambda c: True)
def handle_callback(call: telebot.types.CallbackQuery):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    msg_id  = call.message.message_id
    data    = call.data or ""

    _safe_answer_callback(call.id)

    # ── Admin Panel Home & Burmese Navigation ─────────────────────────────────
    if data == "adm_home_open":
        if not security.is_admin(user_id):
            return
        state.reset(user_id)
        text, kb = _build_admin_home_view()
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        return

    if data in ("adm_home", "adm_cancel_input"):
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
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_stats_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_accounts":
        if not security.is_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_accounts_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_logs":
        if not security.is_admin(user_id):
            return
        kb = telebot.types.InlineKeyboardMarkup()
        kb.add(telebot.types.InlineKeyboardButton("🏠 Admin မီနူး", callback_data="adm_home"))
        bot.edit_message_text(_build_mod_logs_text(), chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data == "adm_broadcast":
        if not security.is_admin(user_id):
            return
        text, kb = _build_broadcast_target_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("bc_target:"):
        if not security.is_admin(user_id):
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
            "🔗 Bot ထည့်သွင်းပြီးသား Group/Channel ကို စာရင်းသွင်းရန်:\n\n"
            "• ထို Channel/Group မှ Post တစ်ခုကို <b>Forward</b> လုပ်ပို့ပါ (သို့)\n"
            "• <code>@channelusername</code> (သို့) <code>-100...</code> Chat ID ရိုက်ထည့်ပါ 👇",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    # ── Registered Groups/Channels Category Management ────────────────────────
    if data == "mod_chats":
        if not security.is_admin(user_id):
            return
        text, kb = _build_mod_chats_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_view:"):
        if not security.is_admin(user_id):
            return
        target_id = data.split(":", 1)[1]
        text, kb = _build_chat_category_view(target_id, show_back=True)
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_setcat:"):
        if not security.is_admin(user_id):
            return
        _, target_id, category = data.split(":", 2)
        if category in sheets.CHAT_CATEGORIES:
            sheets.set_chat_category(target_id, category)
        text, kb = _build_chat_category_view(target_id, show_back=(call.message.chat.type == "private"))
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("chat_remove:"):
        if not security.is_admin(user_id):
            return
        target_id = data.split(":", 1)[1]
        sheets.remove_monitored_chat(target_id)
        text, kb = _build_mod_chats_view()
        bot.edit_message_text(text, chat_id, msg_id, parse_mode="HTML", reply_markup=kb)
        return

    # ── Certificate callbacks ─────────────────────────────────────────────────
    if data == "cert_menu":
        if not security.is_member_of_allowed_chat(bot, user_id):
            bot.send_message(chat_id, MSG.NOT_MEMBER)
            return
        state.reset(user_id)
        donation = sheets.get_latest_donation_by_user(user_id)
        if not donation:
            bot.send_message(chat_id, MSG.NO_CERTIFICATE)
            return
        bot.send_message(
            chat_id,
            f"🎓 <b>လှူဒါန်းမှု လက်မှတ် ထုတ်ယူရန်</b>\n"
            f"အသုံးပြုမည့် ပုံစံကို ရွေးချယ်ပါ (Default: <b>{html.escape(_display_name(call.from_user))}</b>):",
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
        donation = sheets.get_latest_donation_by_user(user_id)
        if not donation:
            bot.send_message(
                chat_id,
                MSG.NO_CERTIFICATE,
                reply_markup=telebot.types.ReplyKeyboardRemove(),
            )
            return
        bot.send_message(
            chat_id,
            "🎓 လက်မှတ် ရွေးချယ်မှုများ 👇",
            reply_markup=telebot.types.ReplyKeyboardRemove(),
        )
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
            bot.send_message(chat_id, MSG.NOT_ADMIN, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        state.reset(user_id)
        bot.send_message(
            chat_id,
            "👨‍💼 Admin ထိန်းချုပ်ခန်းမ",
            reply_markup=telebot.types.ReplyKeyboardRemove(),
        )
        p_text, p_kb = _build_admin_home_view()
        bot.send_message(chat_id, p_text, parse_mode="HTML", reply_markup=p_kb)
        return

    step = state.get_step(user_id)

    # ── Admin broadcast input (text) ──────────────────────────────────────────
    if step == "admin_broadcast" and security.is_admin(user_id):
        _execute_admin_broadcast(message)
        return

    if step == "admin_register_chat" and security.is_admin(user_id):
        _execute_admin_register_chat(message)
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
            bot.send_message(chat_id, MSG.NOT_MEMBER, reply_markup=telebot.types.ReplyKeyboardRemove())
            return
        username = message.from_user.username or message.from_user.first_name or str(user_id)
        _send_welcome(bot, chat_id, user_id, username)
    else:
        cancel_kb = telebot.types.InlineKeyboardMarkup()
        cancel_kb.add(telebot.types.InlineKeyboardButton(MSG.CANCEL_BUTTON, callback_data="cancel"))
        bot.send_message(
            chat_id,
            "⚠️ ကျေးဇူးပြု၍ မှန်ကန်သော အချက်အလက် ပေးပို့ပါ သို့မဟုတ် /cancel နှိပ်ပါ",
            reply_markup=cancel_kb,
        )


# ─── Private Photo & Media handlers (donation screenshot + admin media broadcast)

@bot.message_handler(chat_types=["private"], content_types=["photo"])
def handle_photo(message: telebot.types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    step    = state.get_step(user_id)

    if step == "admin_broadcast" and security.is_admin(user_id):
        _execute_admin_broadcast(message)
        return

    if step == "admin_register_chat" and security.is_admin(user_id):
        _execute_admin_register_chat(message)
        return

    if step != "waiting_screenshot":
        bot.send_message(chat_id, "⚠️ ယခု Screenshot မလိုအပ်သေးပါ။ 💰 လှူဒါန်းမည် ခလုတ်နှိပ်ပြီး ပြန်စပါ")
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


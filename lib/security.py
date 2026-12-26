"""
lib/security.py — Channel membership verification, chat admin checks, and bot permission audits.

Uses Telegram's getChatMember API to:
  1. Verify that a DM user is a member of ALLOWED_CHAT_ID before permitting donation flow.
  2. Verify whether a sender in any group/supergroup/channel is an admin (handling anonymous
     admins, linked channel forwards, and rejecting spoofed external channel senders).
  3. Inspect the bot's own admin permissions in monitored groups/channels.
"""
import time
import telebot
from lib import config

_ADMIN_CACHE_TTL = 2.0
_CHAT_CACHE_TTL = 10.0

# { (chat_id, user_id): (timestamp, is_admin_bool) }
_admin_cache: dict[tuple[int, int], tuple[float, bool]] = {}
# { chat_id: (timestamp, linked_chat_id) }
_linked_chat_cache: dict[int, tuple[float, int | None]] = {}
_bot_id_cache: int | None = None
_bot_username_cache: str | None = None


def clear_security_caches():
    global _bot_id_cache, _bot_username_cache
    _admin_cache.clear()
    _linked_chat_cache.clear()
    _bot_id_cache = None
    _bot_username_cache = None


clear_caches = clear_security_caches


def get_bot_id(bot: telebot.TeleBot) -> int | None:
    global _bot_id_cache, _bot_username_cache
    if _bot_id_cache is not None:
        return _bot_id_cache
    try:
        me = bot.get_me()
        _bot_id_cache = me.id
        _bot_username_cache = getattr(me, "username", None)
        return _bot_id_cache
    except Exception as e:
        print(f"[security] get_me failed: {e}")
        return None


def get_bot_username(bot: telebot.TeleBot) -> str:
    global _bot_id_cache, _bot_username_cache
    if _bot_username_cache:
        return _bot_username_cache
    try:
        me = bot.get_me()
        _bot_id_cache = me.id
        _bot_username_cache = getattr(me, "username", "") or ""
        return _bot_username_cache
    except Exception as e:
        print(f"[security] get_me(username) failed: {e}")
        return ""


def invalidate_admin_cache(chat_id: int | None = None, user_id: int | None = None):
    if chat_id is None and user_id is None:
        _admin_cache.clear()
        return
    keys = [
        k for k in _admin_cache
        if (chat_id is None or k[0] == chat_id) and (user_id is None or k[1] == user_id)
    ]
    for k in keys:
        _admin_cache.pop(k, None)


def is_member_of_allowed_chat(bot: telebot.TeleBot, user_id: int) -> bool:
    """
    Returns True if the user is a global admin or a member, admin, or creator
    of the configured ALLOWED_CHAT_ID channel/group. Returns False otherwise.
    """
    if is_admin(user_id):
        return True
    try:
        member = bot.get_chat_member(config.ALLOWED_CHAT_ID, user_id)
        return member.status in ("member", "administrator", "creator", "restricted")
    except telebot.apihelper.ApiTelegramException as e:
        print(f"[security] getChatMember failed for user {user_id}: {e}")
        return False
    except Exception as e:
        print(f"[security] Unexpected error checking membership: {e}")
        return False


def get_admin_role(user_id: int | None) -> str | None:
    """Return canonical role ('Super Admin', 'Admin', 'Finance') or None if not an officer."""
    if user_id is None:
        return None
    if user_id in config.ADMIN_IDS:
        return "Super Admin"
    try:
        from lib import sheets
        return sheets.get_admin_role(user_id, include_env=False)
    except Exception:
        return None


def is_admin(user_id: int | None) -> bool:
    """Returns True if user_id holds any active officer role (Super Admin, Admin, or Finance)."""
    return get_admin_role(user_id) is not None


def is_super_admin(user_id: int | None) -> bool:
    """Returns True if user_id is a Super Admin (config.ADMIN_IDS or Sheet role 'Super Admin')."""
    return get_admin_role(user_id) == "Super Admin"


def can_manage_finance(user_id: int | None) -> bool:
    """Finance Officers and Super Admins can view/verify donations, stats, accounts & sheets."""
    return get_admin_role(user_id) in ("Super Admin", "Finance")


def can_manage_groups(user_id: int | None) -> bool:
    """Group/Channel Admins and Super Admins can manage chats, broadcasts, moderation & reports."""
    return get_admin_role(user_id) in ("Super Admin", "Admin")


def get_notification_recipients(scope: str = "all") -> list[int]:
    """
    Return sorted officer Telegram user IDs for a notification scope:
      - 'finance': Super Admin + Finance Officers
      - 'groups':  Super Admin + Group/Channel Admins
      - 'super':   Super Admin only
      - 'all':     all active officers
    """
    s = (scope or "all").strip().lower()
    if s == "finance":
        wanted = ("Super Admin", "Finance")
    elif s == "groups":
        wanted = ("Super Admin", "Admin")
    elif s == "super":
        wanted = ("Super Admin",)
    else:
        wanted = ("Super Admin", "Admin", "Finance")
    try:
        from lib import sheets
        return sheets.get_admin_ids_by_roles(*wanted, include_env=True)
    except Exception:
        return sorted(config.ADMIN_IDS)


def _get_linked_chat_id(bot: telebot.TeleBot, chat_id: int) -> int | None:
    now = time.time()
    cached = _linked_chat_cache.get(chat_id)
    if cached and (now - cached[0]) < _CHAT_CACHE_TTL:
        return cached[1]
    try:
        chat = bot.get_chat(chat_id)
        linked_id = getattr(chat, "linked_chat_id", None)
        _linked_chat_cache[chat_id] = (now, linked_id)
        return linked_id
    except Exception as e:
        print(f"[security] get_chat({chat_id}) failed: {e}")
        return None


def is_chat_admin(
    bot: telebot.TeleBot,
    chat_id: int,
    user_id: int | None = None,
    message: telebot.types.Message | None = None,
) -> bool:
    """
    Return True if the message sender is an administrator or creator of chat_id,
    or is in global ADMIN_IDS.

    Handles:
      - Channel posts (chat.type == 'channel') -> True
      - Anonymous admins (sender_chat.id == chat_id) -> True
      - Official linked channel auto-forwards (from_user.id == 777000 and linked_chat_id matches) -> True
      - Spoofed external channel senders (sender_chat.id != chat_id) -> False
    """
    if message is not None:
        if getattr(message.chat, "type", "") == "channel":
            return True

        sender_chat = getattr(message, "sender_chat", None)
        from_user = getattr(message, "from_user", None)
        if sender_chat is not None:
            if sender_chat.id == chat_id:
                return True
            # Telegram Service Account (777000) auto-forwarding from the group's linked channel
            if from_user and from_user.id == 777000:
                linked_id = _get_linked_chat_id(bot, chat_id)
                if linked_id is not None and sender_chat.id == linked_id:
                    return True
            # External channel posting via Channel_Bot (136817688) is NOT an admin!
            return False

        if user_id is None and from_user is not None:
            user_id = from_user.id

    if user_id is None:
        return False

    if can_manage_groups(user_id):
        return True

    key = (chat_id, user_id)
    now = time.time()
    cached = _admin_cache.get(key)
    if cached and (now - cached[0]) < _ADMIN_CACHE_TTL:
        return cached[1]

    try:
        member = bot.get_chat_member(chat_id, user_id)
        allowed = getattr(member, "status", "") in ("administrator", "creator")
        _admin_cache[key] = (now, allowed)
        return allowed
    except Exception as e:
        print(f"[security] is_chat_admin({chat_id}, {user_id}) failed: {e}")
        return False


def get_bot_chat_permissions(bot: telebot.TeleBot, chat_id: int) -> dict:
    """Inspect the bot's own admin rights in a channel or group."""
    bot_id = get_bot_id(bot)
    result = {
        "ok": False,
        "status": "unknown",
        "is_admin": False,
        "can_delete_messages": False,
        "can_restrict_members": False,
        "can_post_messages": False,
    }
    if bot_id is None:
        return result
    try:
        member = bot.get_chat_member(chat_id, bot_id)
        status = getattr(member, "status", "unknown")
        is_adm = status in ("administrator", "creator")
        result.update({
            "ok": True,
            "status": status,
            "is_admin": is_adm,
            "can_delete_messages": bool(getattr(member, "can_delete_messages", False) or status == "creator"),
            "can_restrict_members": bool(getattr(member, "can_restrict_members", False) or status == "creator"),
            "can_post_messages": bool(getattr(member, "can_post_messages", False) or status == "creator"),
        })
    except Exception as e:
        result["error"] = str(e)
    return result

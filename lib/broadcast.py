"""
lib/broadcast.py — Broadcast text or media messages to registered users, groups, and channels.
"""
import telebot
from lib import sheets


def broadcast_message(bot: telebot.TeleBot, text: str) -> tuple[int, int]:
    """
    Send plain/HTML text to all users in the Users sheet.

    Returns:
        (sent_count, failed_count)
    """
    user_ids = sheets.get_all_user_ids()
    sent = 0
    failed = 0
    for uid in user_ids:
        try:
            bot.send_message(uid, text, parse_mode="HTML")
            sent += 1
        except Exception as e:
            print(f"[broadcast] Failed to send to {uid}: {e}")
            failed += 1
    return sent, failed


def broadcast_copy_to_targets(
    bot: telebot.TeleBot,
    from_chat_id: int,
    message_id: int,
    target_ids: list[int],
) -> tuple[int, int]:
    """
    Copy any message (text, photo, video, PDF/document, audio, voice, animation)
    to a list of target chat/user IDs without 'Forwarded from' headers.
    """
    seen: set[int] = set()
    sent = 0
    failed = 0
    for tid in target_ids:
        if tid in seen:
            continue
        seen.add(tid)
        try:
            bot.copy_message(chat_id=tid, from_chat_id=from_chat_id, message_id=message_id)
            sent += 1
        except Exception as e:
            print(f"[broadcast] copy_message failed for {tid}: {e}")
            failed += 1
    return sent, failed


def get_target_ids(target: str) -> list[int]:
    """
    Resolve a broadcast target key into deduplicated Telegram chat/user IDs:
      - 'USERS': all registered DM users
      - 'ALL_CHATS': all active monitored groups & channels
      - 'EVERYONE': all active chats + all registered DM users
      - 'Primary' | 'Middle' | 'High' | 'Schoolwide' | 'Teachers': chats in that category
    """
    if target == "USERS":
        return sheets.get_all_user_ids()
    if target == "EVERYONE":
        return sheets.get_chat_ids_by_category("ALL_CHATS") + sheets.get_all_user_ids()
    return sheets.get_chat_ids_by_category(target)

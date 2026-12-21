"""
lib/state.py — In-memory conversation state & strike manager.

State machine steps:
  idle                → not in a flow
  waiting_student_id  → asked for student ID (e.g. G9A001)
  waiting_class       → asked to choose class
  waiting_method      → asked to choose KBZ, Wave, or NUG
  waiting_amount      → asked to type amount
  waiting_screenshot  → asked to send payment screenshot
  waiting_cert_name   → user tapped custom certificate name button
  processing          → screenshot received, OCR/Drive/Sheets running
  admin_broadcast     → admin selected target, waiting for text or media to broadcast
  admin_register_chat → admin tapped Register Existing Chat, waiting for @username/ID/forward
  admin_edit_amount   → admin is entering verified amount (Ks) to confirm a pending donation
"""
import time
from typing import Optional

# { user_id: { "step": str, "data": dict, "last_active": float } }
_states: dict[int, dict] = {}

# Rate limiter: { user_id: last_submission_timestamp }
_rate_limits: dict[int, float] = {}

# Moderation strikes: { (chat_id, user_id): count }
_strikes: dict[tuple[int, int], int] = {}


def _sync_from_sheet_if_idle(user_id: int):
    """Hydrate in-memory state from Users sheet when serverless container cold-starts or is stale."""
    if not user_id or user_id <= 0:
        return
    cur_step = _states.get(user_id, {}).get("step", "idle")
    if cur_step != "idle":
        return
    try:
        from lib import sheets
        sess = sheets.load_user_session(user_id)
        if sess and sess.get("step") and sess.get("step") != "idle":
            _states[user_id] = {
                "step": sess["step"],
                "data": dict(sess.get("data", {})),
                "last_active": time.time(),
            }
    except Exception:
        pass


def _persist_to_sheet(user_id: int):
    """Best-effort write-through of active DM step/data to Users sheet across Vercel containers."""
    if not user_id or user_id <= 0:
        return
    try:
        from lib import sheets
        entry = _states.get(user_id)
        if not entry:
            sheets.save_user_session(user_id, "idle", {})
        else:
            sheets.save_user_session(user_id, entry.get("step", "idle"), dict(entry.get("data", {})))
    except Exception:
        pass


def get_step(user_id: int) -> str:
    _sync_from_sheet_if_idle(user_id)
    return _states.get(user_id, {}).get("step", "idle")


def get_data(user_id: int) -> dict:
    _sync_from_sheet_if_idle(user_id)
    return _states.get(user_id, {}).get("data", {})


def set_step(user_id: int, step: str):
    if user_id not in _states:
        _states[user_id] = {"step": step, "data": {}, "last_active": time.time()}
    else:
        _states[user_id]["step"] = step
        _states[user_id]["last_active"] = time.time()
    _persist_to_sheet(user_id)


def update_data(user_id: int, **kwargs):
    _sync_from_sheet_if_idle(user_id)
    if user_id not in _states:
        _states[user_id] = {"step": "idle", "data": {}, "last_active": time.time()}
    _states[user_id]["data"].update(kwargs)
    _states[user_id]["last_active"] = time.time()
    _persist_to_sheet(user_id)


def reset(user_id: int):
    _states.pop(user_id, None)
    _persist_to_sheet(user_id)


def check_rate_limit(user_id: int, limit_seconds: int) -> Optional[int]:
    """Returns None if allowed, or seconds remaining if rate-limited."""
    now = time.time()
    last = _rate_limits.get(user_id)
    if last is None:
        return None
    elapsed = now - last
    if elapsed < limit_seconds:
        return int(limit_seconds - elapsed)
    return None


def record_submission(user_id: int):
    _rate_limits[user_id] = time.time()


def add_strike(chat_id: int, user_id: int) -> int:
    key = (chat_id, user_id)
    _strikes[key] = _strikes.get(key, 0) + 1
    return _strikes[key]


def get_strikes(chat_id: int, user_id: int) -> int:
    return _strikes.get((chat_id, user_id), 0)


def reset_strikes(chat_id: int, user_id: int):
    _strikes.pop((chat_id, user_id), None)


def cleanup_stale(max_age_seconds: int = 3600):
    now = time.time()
    stale = [uid for uid, s in _states.items()
             if now - s.get("last_active", 0) > max_age_seconds]
    for uid in stale:
        _states.pop(uid, None)

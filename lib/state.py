"""
lib/state.py — Ultra-fast Distributed State & Rate-Limiting Manager.

Storage hierarchy (sub-10ms distributed when Vercel KV / Upstash Redis is configured):
  1. Upstash Redis / Vercel KV REST API (KV_REST_API_URL / UPSTASH_REDIS_REST_URL)
     with persistent HTTP keepalive Session for <10ms multi-container state & rate limits.
  2. Local in-memory RAM cache (instant <1ms within warm instance).
  3. Automatic Google Sheets Users tab fallback when distributed KV env vars are unset.
"""
import json
import os
import time
from typing import Optional
import requests

# { user_id: { "step": str, "data": dict, "last_active": float } }
_states: dict[int, dict] = {}

# Local rate limiter fallback: { user_id: last_submission_timestamp }
_rate_limits: dict[int, float] = {}

# Local moderation strikes fallback: { (chat_id, user_id): count }
_strikes: dict[tuple[int, int], int] = {}

_STATE_TTL = 7200
_STRIKE_TTL = 86400
_kv_session: requests.Session | None = None


def _kv_config() -> tuple[str, str]:
    url = (
        os.getenv("KV_REST_API_URL", "").strip()
        or os.getenv("UPSTASH_REDIS_REST_URL", "").strip()
    )
    tok = (
        os.getenv("KV_REST_API_TOKEN", "").strip()
        or os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()
    )
    return url.rstrip("/"), tok


def is_distributed_enabled() -> bool:
    url, tok = _kv_config()
    return bool(url and tok)


def backend_name() -> str:
    return "redis_kv" if is_distributed_enabled() else "memory_sheets"


def _kv_request(*cmd_parts) -> object:
    """Execute one Upstash/Vercel KV REST command over a pooled HTTPS session."""
    global _kv_session
    url, tok = _kv_config()
    if not url or not tok:
        return None
    if _kv_session is None:
        _kv_session = requests.Session()
        _kv_session.headers.update({"Authorization": f"Bearer {tok}"})
    try:
        r = _kv_session.post(url, json=list(cmd_parts), timeout=1.5)
        if r.status_code == 200:
            return r.json().get("result")
    except Exception as e:
        print(f"[state] KV REST call failed (using fallback): {e}")
    return None


def kv_get_json(key: str):
    raw = _kv_request("GET", key)
    if not raw:
        return None
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None


def kv_set_json(key: str, value, ex: int | None = None) -> bool:
    payload = json.dumps(value, ensure_ascii=False)
    if ex and ex > 0:
        return _kv_request("SET", key, payload, "EX", int(ex)) == "OK"
    return _kv_request("SET", key, payload) == "OK"


def _sync_from_backend_if_idle(user_id: int):
    """Hydrate in-memory state from KV/Redis (<10ms) or Users Google Sheet on cold start."""
    if not user_id or user_id <= 0:
        return
    cur_step = _states.get(user_id, {}).get("step", "idle")
    if cur_step != "idle":
        return

    if is_distributed_enabled():
        sess = kv_get_json(f"don:state:{user_id}")
        if isinstance(sess, dict) and sess.get("step") and sess.get("step") != "idle":
            _states[user_id] = {
                "step": sess["step"],
                "data": dict(sess.get("data", {})),
                "last_active": time.time(),
            }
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


def _persist_state(user_id: int):
    """Persist DM state to distributed Redis/KV (<10ms) or fallback Users Google Sheet."""
    if not user_id or user_id <= 0:
        return
    entry = _states.get(user_id)
    if is_distributed_enabled():
        if not entry or entry.get("step") == "idle":
            _kv_request("DEL", f"don:state:{user_id}")
        else:
            kv_set_json(
                f"don:state:{user_id}",
                {"step": entry.get("step", "idle"), "data": dict(entry.get("data", {}))},
                ex=_STATE_TTL,
            )
        return

    try:
        from lib import sheets
        if not entry:
            sheets.save_user_session(user_id, "idle", {})
        else:
            sheets.save_user_session(user_id, entry.get("step", "idle"), dict(entry.get("data", {})))
    except Exception:
        pass


def get_step(user_id: int) -> str:
    _sync_from_backend_if_idle(user_id)
    return _states.get(user_id, {}).get("step", "idle")


def get_data(user_id: int) -> dict:
    _sync_from_backend_if_idle(user_id)
    return _states.get(user_id, {}).get("data", {})


def set_step(user_id: int, step: str):
    if user_id not in _states:
        _states[user_id] = {"step": step, "data": {}, "last_active": time.time()}
    else:
        _states[user_id]["step"] = step
        _states[user_id]["last_active"] = time.time()
    _persist_state(user_id)


def update_data(user_id: int, **kwargs):
    _sync_from_backend_if_idle(user_id)
    if user_id not in _states:
        _states[user_id] = {"step": "idle", "data": {}, "last_active": time.time()}
    _states[user_id]["data"].update(kwargs)
    _states[user_id]["last_active"] = time.time()
    _persist_state(user_id)


def reset(user_id: int):
    _states.pop(user_id, None)
    _persist_state(user_id)


def check_rate_limit(user_id: int, limit_seconds: int) -> Optional[int]:
    """Returns None if allowed, or seconds remaining if rate-limited (distributed in Redis/KV)."""
    if is_distributed_enabled():
        ttl = _kv_request("TTL", f"don:rate:{user_id}")
        if isinstance(ttl, int) and ttl > 0:
            return ttl
        return None
    now = time.time()
    last = _rate_limits.get(user_id)
    if last is None:
        return None
    elapsed = now - last
    if elapsed < limit_seconds:
        return int(limit_seconds - elapsed)
    return None


def record_submission(user_id: int, limit_seconds: int = 60):
    _rate_limits[user_id] = time.time()
    if is_distributed_enabled() and limit_seconds > 0:
        _kv_request("SET", f"don:rate:{user_id}", "1", "EX", int(limit_seconds))


def add_strike(chat_id: int, user_id: int) -> int:
    key = (chat_id, user_id)
    if is_distributed_enabled():
        cnt = _kv_request("INCR", f"mod:strike:{chat_id}:{user_id}")
        if isinstance(cnt, int):
            _kv_request("EXPIRE", f"mod:strike:{chat_id}:{user_id}", _STRIKE_TTL)
            _strikes[key] = cnt
            return cnt
    _strikes[key] = _strikes.get(key, 0) + 1
    return _strikes[key]


def get_strikes(chat_id: int, user_id: int) -> int:
    if is_distributed_enabled():
        raw = _kv_request("GET", f"mod:strike:{chat_id}:{user_id}")
        if raw is not None and str(raw).isdigit():
            return int(raw)
    return _strikes.get((chat_id, user_id), 0)


def reset_strikes(chat_id: int, user_id: int):
    _strikes.pop((chat_id, user_id), None)
    if is_distributed_enabled():
        _kv_request("DEL", f"mod:strike:{chat_id}:{user_id}")


def cleanup_stale(max_age_seconds: int = 3600):
    now = time.time()
    stale = [uid for uid, s in _states.items()
             if now - s.get("last_active", 0) > max_age_seconds]
    for uid in stale:
        _states.pop(uid, None)

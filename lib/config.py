"""
lib/config.py — Load and validate all environment variables.
"""
import os
import base64
import json

try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass


def _require(name: str) -> str:
    val = os.getenv(name)
    if not val:
        raise EnvironmentError(f"Missing required environment variable: {name}")
    return val


def _optional(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _load_service_account_info() -> dict:
    sa_b64 = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON_BASE64", "")
    if sa_b64:
        try:
            return json.loads(base64.b64decode(sa_b64).decode("utf-8"))
        except Exception as e:
            raise ValueError(f"Failed to decode GOOGLE_SERVICE_ACCOUNT_JSON_BASE64: {e}")

    sa_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
    if sa_file and os.path.exists(sa_file):
        with open(sa_file, "r", encoding="utf-8") as f:
            return json.load(f)

    raise EnvironmentError(
        "Missing required environment variable: GOOGLE_SERVICE_ACCOUNT_JSON_BASE64"
    )


# ─── Telegram ─────────────────────────────────────────────────────────────────
BOT_TOKEN: str = _require("BOT_TOKEN")

_admin_raw = _optional("ADMIN_IDS", "")
ADMIN_IDS: list[int] = [int(x.strip()) for x in _admin_raw.split(",") if x.strip().isdigit()]

# The channel/group users must be members of (e.g. "@mychannel" or -1001234567890)
ALLOWED_CHAT_ID: str = _require("ALLOWED_CHAT_ID")

WEBHOOK_SECRET: str = _optional("WEBHOOK_SECRET", "")

# ─── Google ───────────────────────────────────────────────────────────────────
GOOGLE_SPREADSHEET_ID: str = _require("GOOGLE_SPREADSHEET_ID")
GOOGLE_DRIVE_FOLDER_ID: str = _require("GOOGLE_DRIVE_FOLDER_ID")

SERVICE_ACCOUNT_INFO: dict = _load_service_account_info()

# ─── OCR & Optional AI Moderation ─────────────────────────────────────────────
OCR_SPACE_API_KEY: str = _optional("OCR_SPACE_API_KEY", "helloworld")
GEMINI_API_KEY: str = _optional("GEMINI_API_KEY", "")
OPENAI_API_KEY: str = _optional("OPENAI_API_KEY", "")
SIGHTENGINE_API_USER: str = _optional("SIGHTENGINE_API_USER", "")
SIGHTENGINE_API_SECRET: str = _optional("SIGHTENGINE_API_SECRET", "")

# ─── Settings ─────────────────────────────────────────────────────────────────
RATE_LIMIT_SECONDS: int = int(_optional("RATE_LIMIT_SECONDS", "60"))
MOD_WARN_COOLDOWN_SECONDS: int = int(_optional("MOD_WARN_COOLDOWN_SECONDS", "15"))
MOD_AUTO_MUTE_STRIKES: int = int(_optional("MOD_AUTO_MUTE_STRIKES", "3"))
MOD_MUTE_MINUTES: int = int(_optional("MOD_MUTE_MINUTES", "60"))

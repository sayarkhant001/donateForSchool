"""
lib/moderation.py — Bilingual (Burmese + English) K-12 School Security & Moderation Engine.

Enforces on all channels and groups where the bot is present:
  1. Admin-only links:
     - Blocks URLs, hidden text_links, inline URL buttons, obfuscated domains,
       Telegram invite links, and external channel masquerading for non-admins.
  2. Bilingual harassment, bullying, profanity & NSFW text protection:
     - English + Burmese Unicode + Zawgyi + Romanized Burmese ("Burglish")
     - Unicode NFKC, invisible zero-width char stripping, Cyrillic/Greek homoglyph folding,
       leetspeak & separated-letter de-obfuscation, and Scunthorpe-safe boundary matching.
     - Admin-managed custom banned word list.
  3. Nude-proof media protection:
     - Inspects photos, videos (thumbnail), animations/GIFs, video notes, stickers
       (set name + thumbnail), documents (filename + image bytes/thumbnail), and
       media spoilers.
     - Supports Cloud AI SafeSearch / Sightengine / OpenAI / Gemini Vision when configured,
       plus a built-in Pillow YCbCr+HSV skin-exposure analyzer (with receipt/document guard)
       and optional Strict Media Lock mode.
"""
import base64
import html
import io
import json
import math
import re
import time
import unicodedata
from typing import Any

import requests
import telebot
from PIL import Image

from lib import config, messages as MSG, phash, security, sheets, state

# ─── Rate-limited chat warning cooldowns ──────────────────────────────────────
# { (chat_id, user_id): last_warn_ts }
_warn_cooldowns: dict[tuple[int, int], float] = {}

# ─── Invisible & Homoglyph Normalization ──────────────────────────────────────

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad\u034f]")

_HOMOGLYPH_MAP = str.maketrans({
    # Cyrillic lowercase & uppercase lookalikes
    "\u0430": "a", "\u0410": "a",
    "\u0435": "e", "\u0415": "e",
    "\u043e": "o", "\u041e": "o",
    "\u0440": "p", "\u0420": "p",
    "\u0441": "c", "\u0421": "c",
    "\u0445": "x", "\u0425": "x",
    "\u0443": "y", "\u0423": "y",
    "\u0456": "i", "\u0406": "i",
    "\u0455": "s", "\u0405": "s",
    "\u0458": "j", "\u0408": "j",
    "\u043a": "k", "\u041a": "k",
    "\u043c": "m", "\u041c": "m",
    "\u043d": "h", "\u041d": "h",
    "\u0442": "t", "\u0422": "t",
    "\u0432": "b", "\u0412": "b",
    # Greek lookalikes
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p",
    "\u03ba": "k", "\u03b9": "i", "\u03c5": "u", "\u03bd": "v",
})

_LEET_MAP = str.maketrans({
    "@": "a", "4": "a",
    "3": "e",
    "1": "i", "!": "i", "|": "i",
    "0": "o",
    "5": "s", "$": "s",
    "7": "t", "+": "t",
    "8": "b",
})


def _normalize_zawgyi_to_unicode(text: str, force: bool = False) -> str:
    """
    Lightweight Zawgyi-One -> Myanmar Unicode normalizer for moderation matching.
    Handles common Zawgyi codepoints & visual 'ေ' (\u1031) / 'ြ' (\u103b) prefix
    ordering so Zawgyi slurs/NSFW terms map onto our Burmese Unicode ruleset.
    """
    if not any("\u1000" <= ch <= "\u109f" for ch in text):
        return text

    if not force:
        has_zg_marker = bool(
            re.search(r"[\u1060-\u1097\u105a]", text)
            or re.search(r"\u1039(?![\u1000-\u1021])", text)
            or re.search(r"(?:^|[^\u1000-\u1021\u103b-\u103e])\u1031[\u1000-\u1021\u103b-\u103e]", text)
        )
        if not has_zg_marker:
            return text

    s = text
    # Simultaneous single-char Zawgyi -> Unicode swaps
    char_swap = str.maketrans({
        "\u106a": "\u1009",
        "\u106b": "\u100a",
        "\u108f": "\u1014",
        "\u1090": "\u101b",
        "\u1086": "\u103f",
        "\u107b": "\u103b",
        "\u107c": "\u103b",
        "\u107d": "\u103b",  # Zawgyi short ya-pint -> Unicode ျ
        "\u103a": "\u103b",  # Zawgyi ya-pint -> Unicode ျ
        "\u103b": "\u103c",  # Zawgyi ya-yit -> Unicode ြ
        "\u107e": "\u103c",
        "\u107f": "\u103c",
        "\u1080": "\u103c",
        "\u1081": "\u103c",
        "\u1082": "\u103c",
        "\u1083": "\u103c",
        "\u1084": "\u103c",
        "\u103c": "\u103d",  # Zawgyi wa-hswe -> Unicode ွ
        "\u103d": "\u103e",  # Zawgyi ha-htoe -> Unicode ှ
        "\u1094": "\u1037",
        "\u1095": "\u1037",
        "\u1033": "\u102f",
        "\u1034": "\u1030",
        "\u1039": "\u103a",  # Zawgyi killer -> Unicode asat
    })
    s = s.translate(char_swap)
    s = s.replace("\u105a", "\u102b\u103a")
    s = s.replace("\u1088", "\u103e\u102f")
    s = s.replace("\u1089", "\u103e\u1030")
    s = s.replace("\u108a", "\u103d\u103e")
    s = s.replace("\u108e", "\u102d\u1036")
    s = s.replace("\u1064", "\u1004\u103a\u1039")

    # Reorder pre-consonant ya-yit (\u103c) and pre-base vowel (\u1031) to logical Unicode order
    s = re.sub(r"\u103c([\u1000-\u1021])", "\\1\u103c", s)
    s = re.sub(r"\u1031([\u103b-\u103e]*)([\u1000-\u1021])([\u103b-\u103e]*)", "\\2\\1\\3\u1031", s)
    return s


def normalize_text(text: str) -> str:
    """Normalize text across NFKC, invisible chars, homoglyphs, and Zawgyi."""
    if not text:
        return ""
    s = _ZERO_WIDTH_RE.sub("", text)
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(_HOMOGLYPH_MAP)
    s = _normalize_zawgyi_to_unicode(s)
    return s


# ─── Link Detection ───────────────────────────────────────────────────────────

_KNOWN_TLDS = (
    "com|net|org|edu|gov|mm|co|io|me|xyz|info|biz|tv|gg|to|cc|ru|cn|uk|us|"
    "app|dev|site|online|club|vip|xxx|porn|sex|adult|live|tk|ml|ga|cf|top|"
    "pro|shop|store|link|click|ly|gl|ai|so|in|be|gd|page|news|blog|wiki"
)

_URL_PATTERNS = [
    re.compile(r"(?:https?|ftp|tg|mailto|javascript)\s*:\s*//\S+|tg://\S+|mailto:\S+", re.IGNORECASE),
    re.compile(r"\b(?:t|telegram)\.(?:me|dog)/[A-Za-z0-9_+/\-?=&]+", re.IGNORECASE),
    re.compile(r"\bwww\.[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+(?:/\S*)?", re.IGNORECASE),
    re.compile(
        rf"(?<![A-Za-z0-9@])(?:[A-Za-z0-9\-]+\.)+(?:{_KNOWN_TLDS})(?:/[^\s]*)?\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?/\S+", re.IGNORECASE),
]

_OBFUSCATED_DOT_RE = re.compile(r"\s*(?:\[dot\]|\(dot\)|\{dot\}|<dot>|\s+dot\s+)\s*", re.IGNORECASE)
_OBFUSCATED_COLON_RE = re.compile(r"\s*(?:\[:\]|\(:\))\s*")
_SPACED_SCHEME_RE = re.compile(r"\bh\s*t\s*t\s*p\s*s?\s*:\s*/\s*/", re.IGNORECASE)

_BAD_MENTION_HINTS = (
    "porn", "nude", "xxx", "sex", "adult", "18", "hentai", "onlyfans",
    "escort", "casino", "bet", "spam", "vip", "leak", "apya",
)


def _iter_inline_urls(reply_markup: Any) -> list[str]:
    urls = []
    kb = getattr(reply_markup, "inline_keyboard", None)
    if not kb:
        return urls
    for row in kb:
        for btn in row:
            for attr in ("url", "login_url", "web_app"):
                val = getattr(btn, attr, None)
                if val:
                    u = getattr(val, "url", val) if not isinstance(val, str) else val
                    if u:
                        urls.append(str(u))
    return urls


def detect_links_in_text(text: str) -> tuple[bool, str]:
    """Detect raw or obfuscated URLs/links inside a string."""
    if not text:
        return False, ""
    norm = normalize_text(text)
    if _SPACED_SCHEME_RE.search(norm):
        return True, "spaced URL scheme"

    deobf = _OBFUSCATED_COLON_RE.sub(":", _OBFUSCATED_DOT_RE.sub(".", norm))
    for candidate in (norm, deobf):
        for pat in _URL_PATTERNS:
            m = pat.search(candidate)
            if m:
                return True, m.group(0)[:80]
    return False, ""


def detect_links(message: telebot.types.Message, block_mentions: bool = False) -> tuple[bool, str]:
    """
    Detect any link in a Telegram message:
      - entities & caption_entities (url, text_link, suspicious/blocked mentions)
      - inline keyboard URL buttons (e.g. forwarded channel promos)
      - link_preview_options / quote text
      - raw & obfuscated URLs in text/caption
    """
    text = getattr(message, "text", None) or ""
    caption = getattr(message, "caption", None) or ""

    for ent_list, src_text in (
        (getattr(message, "entities", None) or [], text),
        (getattr(message, "caption_entities", None) or [], caption),
    ):
        for ent in ent_list:
            etype = getattr(ent, "type", "")
            if etype == "url":
                offset = getattr(ent, "offset", 0)
                length = getattr(ent, "length", 0)
                snippet = src_text[offset:offset + length] if length else "url entity"
                return True, f"url:{snippet[:60]}"
            if etype == "text_link":
                url = getattr(ent, "url", "") or "hidden hyperlink"
                return True, f"text_link:{url[:60]}"
            if etype == "mention":
                offset = getattr(ent, "offset", 0)
                length = getattr(ent, "length", 0)
                m_text = src_text[offset:offset + length].lower() if length else ""
                if block_mentions or any(h in m_text for h in _BAD_MENTION_HINTS):
                    return True, f"mention:{m_text[:40]}"

    inline_urls = _iter_inline_urls(getattr(message, "reply_markup", None))
    if inline_urls:
        return True, f"button_url:{inline_urls[0][:60]}"

    lpo = getattr(message, "link_preview_options", None)
    if lpo and getattr(lpo, "url", None):
        return True, f"preview:{str(lpo.url)[:60]}"

    quote = getattr(message, "quote", None)
    quote_text = getattr(quote, "text", "") if quote else ""

    poll = getattr(message, "poll", None)
    poll_texts = []
    if poll:
        if getattr(poll, "question", None):
            poll_texts.append(poll.question)
        for opt in (getattr(poll, "options", None) or []):
            if getattr(opt, "text", None):
                poll_texts.append(opt.text)

    for body in [text, caption, quote_text, *poll_texts]:
        found, detail = detect_links_in_text(body)
        if found:
            return True, detail

    return False, ""


# ─── Bilingual Harassment, Bullying & NSFW Text Rules ─────────────────────────

# 1. English word-boundary NSFW / nudity solicitation terms
_EN_NSFW_WORDS = {
    "nude", "nudes", "nudity", "porn", "porno", "pornography", "pornhub",
    "xvideos", "xnxx", "xhamster", "redtube", "youporn", "onlyfans", "hentai",
    "nsfw", "xxx", "sexting", "blowjob", "handjob", "rimjob", "footjob",
    "cumshot", "creampie", "gangbang", "bukkake", "deepthroat", "dildo",
    "vibrator", "masturbate", "masturbation", "jerkoff", "jackoff", "fap",
    "pussy", "vagina", "penis", "cock", "dick", "boobs", "tits", "titties",
    "clit", "clitoris", "orgasm", "anal", "bdsm", "incest", "bestiality",
    "pedophile", "pedophilia", "pedo", "csam", "milf", "horny", "erotic",
    "stripper", "camgirl", "camboy", "chaturbate", "slutty",
}

_EN_NSFW_PHRASES = (
    "send nudes", "send nude", "send pics of your body", "show me your body",
    "show bob", "show bobs", "dick pic", "dick pics", "naked pic", "naked photo",
    "take off your clothes", "child porn", "kiddie porn", "underage sex",
    "18+ video", "adult video", "sex video", "porn site",
)

# 2. English profanity, slurs, harassment, violence & self-harm threats
_EN_HARASSMENT_WORDS = {
    "fuck", "fucker", "fucking", "fucked", "fucks", "motherfucker", "motherfucking",
    "shit", "shitty", "bullshit", "dipshit", "horseshit", "shithead",
    "bitch", "bitches", "bitching", "sonofabitch",
    "asshole", "arsehole", "dumbass", "jackass", "smartass", "fatass",
    "bastard", "cunt", "whore", "slut", "skank", "hoe",
    "fag", "faggot", "dyke", "tranny",
    "retard", "retarded",
    "nigger", "nigga",
    "cocksucker", "dickhead", "prick", "wanker", "twat", "kys",
}

_EN_HARASSMENT_PHRASES = (
    "son of a bitch", "kill yourself", "go kill yourself", "go die",
    "hang yourself", "commit suicide", "end your life", "drink bleach",
    "i will kill you", "i'm going to kill you", "im gonna kill you",
    "shoot up the school", "shoot up school", "bring a gun to school",
    "stab you", "beat you up", "nobody likes you", "everyone hates you",
    "you are worthless", "you're worthless", "shut the fuck up", "stfu", "gtfo",
)

# Wildcard-censored profanity patterns (e.g. f**k, f*ck, b**ch, s**t, p**n)
_EN_WILDCARD_RE = re.compile(
    r"\b(?:"
    r"f[\*\_\-\.]{1,3}k(?:ing|ed|er)?|"
    r"s[\*\_\-\.]{1,2}t|"
    r"b[\*\_\-\.]{1,3}ch|"
    r"a[\*\_\-\.]{1,2}hole|"
    r"p[\*\_\-\.]{1,2}n|"
    r"n[\*\_\-\.]{1,2}e(?:s)?|"
    r"c[\*\_\-\.]{1,2}t|"
    r"n[\*\_\-\.]{2,4}[ra]|"
    r"wh[\*\_\-\.]{1,3}e"
    r")\b",
    re.IGNORECASE,
)

# Spaced-out single-letter obfuscation (e.g. "f u c k", "p o r n", "n u d e")
_SPACED_SINGLE_WORDS = (
    "fuck", "shit", "bitch", "cunt", "whore", "slut", "porn", "nude",
    "nudes", "dick", "cock", "pussy", "boobs", "tits", "rape", "kys",
)

# 3. Burmese Unicode NSFW / Sexual / Nudity terms (unambiguous compounds & explicit words)
_MM_NSFW_TERMS = (
    "လီး",
    "စောက်ပတ်", "စောက်ဖုတ်",
    "ဖာသည်", "ဖာခေါင်း", "ပြည့်တန်ဆာ", "မိန်းမပျက်",
    "မအေလိုး", "နှမလိုး", "အမေလိုး", "ဖင်လိုး", "ဖင်ခံ", "ဖင်ချ", "လိုးမယ်", "လိုးချင်", "လိုးတော့", "လိုးပေး",
    "ဂွင်းထု", "ဂွင်းတိုက်", "လီးစုပ်", "လီးတောင်",
    "အပြာကား", "အပြာစာအုပ်", "အပြာပုံ", "ညစ်ညမ်းပုံ", "ညစ်ညမ်းကား", "ညစ်ညမ်းစာ",
    "ကိုယ်တုံးလုံး", "အဝတ်ချွတ်", "အဝတ်မပါ", "ဗလာပုံ",
    "နို့ကိုင်", "နို့ပြ", "နို့စို့", "နို့လှန်", "ဖင်ပြ", "ဖင်ကိုင်", "ဖင်ပုတ်",
    "လိင်ဆက်ဆံ", "လိင်ပုံ", "လိင်ကား", "ကာမစပ်ယှက်", "တဏှာရူး",
    "မုဒိမ်း", "မုဒိမ်းကျင့်",
)

# 4. Burmese Unicode Harassment / Profanity / Threats / Bullying
_MM_HARASSMENT_TERMS = (
    "စောက်ခွက်", "စောက်ကောင်", "စောက်ရူး", "စောက်သုံးမကျ", "စောက်ကျင့်",
    "စောက်ပေါ", "စောက်ကလေး", "စောက်ဆင့်", "စောက်မြင်ကတ်", "စောက်ဂရု",
    "လီးပဲ", "လီးလိုပဲ", "လီးဖြစ်",
    "ခွေးမသား", "ခွေးသား", "ခွေးသူတောင်းစား", "ခွေးကောင်", "ခွေးပါးစပ်",
    "ကလေကချေ", "သူတောင်းစားကောင်",
    "မင်းသေလိုက်", "နင်သေလိုက်", "သေလိုက်တော့", "သွားသေလိုက်",
    "ကိုယ့်ကိုယ်ကိုယ်သတ်သေ", "ကြိုးဆွဲချ",
    "သတ်ပစ်မယ်", "ရိုက်သတ်မယ်", "ဓားနဲ့ထိုးမယ်",
    "နင်ကအရူး", "မင်းကအရူး", "ငတုံးကောင်",
)

# 5. Romanized Burmese ("Burglish") unambiguous vulgarity / harassment / NSFW
_BURGLISH_PHRASES = (
    "ma aye loe", "ma ay loe", "mya aye loe", "ah may loe", "a may loe",
    "hnama loe", "nga loe", "ngar loe",
    "lee pal", "lee pl", "lee loe", "lee sote", "lee su", "lee phit",
    "sauk pat", "sauk phat", "sout pat", "sout phat", "sauk phote",
    "sauk yuu", "sauk yu", "sout yuu", "sauk kaung", "sout kaung",
    "sauk kwat", "sout kwat", "sauk thone ma kya", "sout thone ma kya",
    "sauk kyint", "sout kyint", "sauk paw", "sout paw",
    "phar thal", "phar thay", "phar ma", "phar khaung",
    "khway ma thar", "kway ma thar", "khway thar", "kway thar", "khway kaung",
    "a pyar kar", "apya kar", "a pya kar",
    "gwin htu", "gwin tu", "loe mal", "loe chin", "phin loe", "phin khan",
    "ko tone lone", "koe tone lone",
)

# 6. Metadata / Filename / Sticker-set NSFW hints
_MEDIA_NAME_NSFW_RE = re.compile(
    r"(?:^|[_\-\s\.\d])(?:porn|nude|nudes|nsfw|hentai|xxx|18\+|boobs|tits|pussy|"
    r"dick|cock|onlyfans|ahegao|lewd|bdsm|sex|erotic|ecchi|apya|ညစ်ညမ်း|အပြာ)(?:$|[_\-\s\.\d])",
    re.IGNORECASE,
)


def _collapse_repeats(word: str) -> str:
    """Collapse 3+ repeated characters to 1 or 2 for obfuscation matching (fuuuuck -> fuck)."""
    return re.sub(r"(.)\1{2,}", r"\1", word)


def _check_spaced_obfuscation(text_lower: str) -> str | None:
    """Detect obfuscated words written as single characters separated by spaces/punctuation."""
    # Match runs of >=3 single ASCII letters separated by whitespace/dots/dashes/asterisks/underscores
    for m in re.finditer(r"(?<![a-z])([a-z](?:[\s\.\-\*_]+[a-z]){2,12})(?![a-z])", text_lower):
        collapsed = re.sub(r"[^a-z]", "", m.group(1))
        if collapsed in _SPACED_SINGLE_WORDS:
            return collapsed
    return None


def detect_violating_text(
    text: str,
    custom_words: list[str] | None = None,
    allowed_words: list[str] | None = None,
    use_cloud_ai: bool = True,
) -> tuple[bool, str, str]:
    """
    Analyze text in English, Burmese Unicode, Zawgyi, and Romanized Burmese.

    Returns:
        (is_violating, category, reason)
        category is one of: '', 'nsfw_text', 'harassment', 'banned_word'
    """
    if not text or not text.strip():
        return False, "", ""

    # Strip admin-whitelisted words/phrases before rule evaluation
    working_text = text
    if allowed_words:
        for aw in allowed_words:
            aw_clean = aw.strip()
            if not aw_clean:
                continue
            if any("\u1000" <= ch <= "\u109f" for ch in aw_clean):
                working_text = working_text.replace(aw_clean, " ")
            else:
                working_text = re.sub(
                    rf"(?<![A-Za-z0-9]){re.escape(aw_clean)}(?![A-Za-z0-9])",
                    " ",
                    working_text,
                    flags=re.IGNORECASE,
                )
        if not working_text.strip():
            return False, "", ""

    norm = normalize_text(working_text)
    raw_nfkc = _ZERO_WIDTH_RE.sub("", working_text)
    raw_nfkc = unicodedata.normalize("NFKC", raw_nfkc).translate(_HOMOGLYPH_MAP)
    zg_variant = _normalize_zawgyi_to_unicode(raw_nfkc, force=True)
    lower = norm.lower()

    # 1. Burmese Unicode / Normalized-Zawgyi checks (check raw NFKC, auto-norm, and forced-Zawgyi)
    for variant in (raw_nfkc, norm, zg_variant):
        for term in _MM_NSFW_TERMS:
            if term in variant:
                return True, "nsfw_text", f"Burmese explicit term detected ({term})"

        for term in _MM_HARASSMENT_TERMS:
            if term in variant:
                return True, "harassment", f"Burmese harassment/threat detected ({term})"

    # 2. English & Burglish phrase checks (word-boundary safe)
    # Normalize punctuation between words to single spaces for phrase matching
    phrase_space = re.sub(r"[^a-z0-9\s]+", " ", lower)
    phrase_space = re.sub(r"\s+", " ", phrase_space).strip()

    for phrase in _EN_NSFW_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", phrase_space):
            return True, "nsfw_text", f"English explicit phrase ({phrase})"

    for phrase in _EN_HARASSMENT_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", phrase_space):
            return True, "harassment", f"English harassment/threat ({phrase})"

    for phrase in _BURGLISH_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", phrase_space):
            return True, "harassment", f"Burmese-romanized abuse ({phrase})"

    # 3. English wildcard censoring (f**k, b**ch, etc.) & spaced-letter evasion (f u c k)
    m_wild = _EN_WILDCARD_RE.search(lower)
    if m_wild:
        return True, "harassment", f"Censored profanity ({m_wild.group(0)})"

    spaced_hit = _check_spaced_obfuscation(lower)
    if spaced_hit:
        cat = "nsfw_text" if spaced_hit in {"porn", "nude", "nudes", "dick", "cock", "pussy", "boobs", "tits", "rape"} else "harassment"
        return True, cat, f"Obfuscated term ({spaced_hit})"

    # 4. English token-level + leetspeak + repeated-letter matching (Scunthorpe-safe word boundaries)
    tokens = re.findall(r"[a-z0-9@!$+|]+", lower)
    for tok in tokens:
        if tok in _EN_NSFW_WORDS:
            return True, "nsfw_text", f"Explicit term ({tok})"
        if tok in _EN_HARASSMENT_WORDS:
            return True, "harassment", f"Profanity/harassment ({tok})"

        # Leetspeak & elongated collapse only if token isn't purely digits
        if not tok.isdigit() and len(tok) >= 3:
            deleet = _collapse_repeats(tok.translate(_LEET_MAP))
            # Keep only alpha after leet translation
            deleet_alpha = re.sub(r"[^a-z]", "", deleet)
            if deleet_alpha in _EN_NSFW_WORDS:
                return True, "nsfw_text", f"Obfuscated explicit term ({tok})"
            if deleet_alpha in _EN_HARASSMENT_WORDS:
                return True, "harassment", f"Obfuscated profanity ({tok})"

    # 5. Custom admin banned words
    if custom_words:
        for cw in custom_words:
            cw_norm = normalize_text(cw).strip().lower()
            if not cw_norm:
                continue
            if any("\u1000" <= ch <= "\u109f" for ch in cw_norm):
                if cw_norm in lower:
                    return True, "banned_word", f"Banned term ({cw})"
            else:
                if re.search(rf"(?<![a-z0-9]){re.escape(cw_norm)}(?![a-z0-9])", lower):
                    return True, "banned_word", f"Banned term ({cw})"

    # 6. Optional Cloud AI moderation (only if configured with working API key)
    if use_cloud_ai:
        ai_hit = check_text_moderation_cloud(norm)
        if ai_hit:
            return True, ai_hit["category"], ai_hit["reason"]

    return False, "", ""


def check_text_moderation_cloud(text: str) -> dict | None:
    """
    Optional cloud AI text safety check (OpenAI omni-moderation or Gemini AI Studio).
    Returns {'category': ..., 'reason': ...} if flagged, or None.
    """
    if config.OPENAI_API_KEY:
        try:
            r = requests.post(
                "https://api.openai.com/v1/moderations",
                headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                json={"model": "omni-moderation-latest", "input": text[:2000]},
                timeout=6,
            )
            if r.status_code == 200:
                res = r.json().get("results", [{}])[0]
                if res.get("flagged"):
                    cats = [k for k, v in res.get("categories", {}).items() if v]
                    cat_str = ", ".join(cats)
                    category = "nsfw_text" if any("sexual" in c for c in cats) else "harassment"
                    return {"category": category, "reason": f"AI moderation: {cat_str}"}
        except Exception as e:
            print(f"[moderation] OpenAI text moderation failed: {e}")

    if config.GEMINI_API_KEY and config.GEMINI_API_KEY.startswith("AIza"):
        try:
            prompt = (
                "Classify this K-12 school chat message (English or Burmese) strictly for: "
                "nudity/sexual content, harassment/bullying/profanity, or violence/self-harm. "
                'Respond ONLY as JSON: {"flagged": true/false, "category": "nsfw_text"|"harassment"|"", "reason": "..."}.\n'
                f"Message: {text[:1000]}"
            )
            r = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                params={"key": config.GEMINI_API_KEY},
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=6,
            )
            if r.status_code == 200:
                raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    if parsed.get("flagged"):
                        return {
                            "category": parsed.get("category") or "harassment",
                            "reason": f"Gemini moderation: {parsed.get('reason', 'flagged')}",
                        }
        except Exception as e:
            print(f"[moderation] Gemini text moderation failed: {e}")

    return None


# ─── Nude-Proof Media Analysis ────────────────────────────────────────────────

def analyze_image_nudity_heuristic(image_bytes: bytes, homework_mode: bool = False) -> dict:
    """
    Fast, zero-dependency Pillow image analysis for high skin-exposure detection.

    Combines YCbCr + HSV skin-tone detection with central-region weighting,
    4x4 spatial block peak density, texture variance, and a document/receipt guard
    so white/text screenshots (like payment receipts or homework) are not flagged.
    When homework_mode=True, relaxes desk/paper tolerance so warm-lit homework photos
    on wooden desks are not falsely flagged while high-exposure nudity stays blocked.
    """
    result = {
        "is_nsfw_suspect": False,
        "skin_ratio": 0.0,
        "center_skin_ratio": 0.0,
        "peak_block_skin": 0.0,
        "texture_std": 0.0,
        "is_document_like": False,
        "method": "pillow_heuristic",
    }
    try:
        im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        im.thumbnail((256, 256))
        w, h = im.size
        if w < 16 or h < 16:
            return result

        px = list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())
        total = len(px)

        bright_neutral = 0
        skin_mask = [False] * total
        skin_lums = []

        cx0, cx1 = int(w * 0.20), int(w * 0.80)
        cy0, cy1 = int(h * 0.20), int(h * 0.80)
        center_total = 0
        center_skin = 0

        block_totals = [0] * 16
        block_skins = [0] * 16

        for idx, (r, g, b) in enumerate(px):
            x = idx % w
            y = idx // w

            # Bright near-white neutral check (documents/receipts)
            if r > 215 and g > 215 and b > 215 and max(r, g, b) - min(r, g, b) < 25:
                bright_neutral += 1

            # YCbCr conversion (ITU-R BT.601)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
            cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b

            # RGB dominance + YCbCr + HSV-like saturation guard
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / mx if mx > 0 else 0.0

            is_skin = (
                lum > 55.0
                and 77.0 <= cb <= 129.0
                and 133.0 <= cr <= 175.0
                and r > g
                and r > b
                and (r - g) >= 10
                and 0.12 <= sat <= 0.78
            )

            bx = min(3, (x * 4) // w)
            by = min(3, (y * 4) // h)
            b_idx = by * 4 + bx
            block_totals[b_idx] += 1

            in_center = (cx0 <= x < cx1) and (cy0 <= y < cy1)
            if in_center:
                center_total += 1

            if is_skin:
                skin_mask[idx] = True
                skin_lums.append(lum)
                block_skins[b_idx] += 1
                if in_center:
                    center_skin += 1

        skin_count = len(skin_lums)
        skin_ratio = skin_count / total
        center_ratio = (center_skin / center_total) if center_total else 0.0
        peak_block = max(
            (block_skins[i] / block_totals[i]) if block_totals[i] else 0.0
            for i in range(16)
        )
        white_ratio = bright_neutral / total

        texture_std = 0.0
        if skin_lums:
            mean_lum = sum(skin_lums) / len(skin_lums)
            var = sum((v - mean_lum) ** 2 for v in skin_lums) / len(skin_lums)
            texture_std = math.sqrt(var)

        is_doc = white_ratio >= (0.20 if homework_mode else 0.45)
        if homework_mode:
            suspect = (
                not is_doc
                and skin_ratio >= 0.58
                and center_ratio >= 0.62
                and peak_block >= 0.80
                and texture_std >= 4.5
            )
        else:
            suspect = (
                not is_doc
                and skin_ratio >= 0.44
                and center_ratio >= 0.50
                and peak_block >= 0.72
                and texture_std >= 4.5
            )

        result.update({
            "is_nsfw_suspect": suspect,
            "skin_ratio": round(skin_ratio, 3),
            "center_skin_ratio": round(center_ratio, 3),
            "peak_block_skin": round(peak_block, 3),
            "texture_std": round(texture_std, 2),
            "is_document_like": is_doc,
        })
    except Exception as e:
        print(f"[moderation] analyze_image_nudity_heuristic error: {e}")
    return result


def check_image_nsfw_cloud(image_bytes: bytes) -> dict | None:
    """
    Optional Cloud Vision NSFW check when Sightengine, OpenAI, or Gemini Vision is configured.
    Returns {'is_nsfw': bool, 'reason': str, 'provider': str} or None if unavailable.
    """
    # 1. Sightengine
    if config.SIGHTENGINE_API_USER and config.SIGHTENGINE_API_SECRET:
        try:
            r = requests.post(
                "https://api.sightengine.com/1.0/check.json",
                data={
                    "models": "nudity-2.1,offensive",
                    "api_user": config.SIGHTENGINE_API_USER,
                    "api_secret": config.SIGHTENGINE_API_SECRET,
                },
                files={"media": ("img.jpg", image_bytes, "image/jpeg")},
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                nudity = data.get("nudity", {})
                explicit = max(
                    float(nudity.get("sexual_activity", 0)),
                    float(nudity.get("sexual_display", 0)),
                    float(nudity.get("erotica", 0)),
                    float(nudity.get("very_suggestive", 0)),
                )
                if explicit >= 0.55:
                    return {"is_nsfw": True, "reason": f"Sightengine nudity score={explicit:.2f}", "provider": "sightengine"}
                return {"is_nsfw": False, "reason": "clean", "provider": "sightengine"}
        except Exception as e:
            print(f"[moderation] Sightengine failed: {e}")

    # 2. OpenAI omni-moderation
    if config.OPENAI_API_KEY:
        try:
            b64 = base64.b64encode(image_bytes).decode("ascii")
            r = requests.post(
                "https://api.openai.com/v1/moderations",
                headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                json={
                    "model": "omni-moderation-latest",
                    "input": [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}],
                },
                timeout=10,
            )
            if r.status_code == 200:
                res = r.json().get("results", [{}])[0]
                cats = res.get("categories", {})
                if res.get("flagged") or cats.get("sexual") or cats.get("sexual/minors"):
                    return {"is_nsfw": True, "reason": "OpenAI image safety flagged", "provider": "openai"}
                return {"is_nsfw": False, "reason": "clean", "provider": "openai"}
        except Exception as e:
            print(f"[moderation] OpenAI image moderation failed: {e}")

    # 3. Gemini Vision (only valid AIza keys)
    if config.GEMINI_API_KEY and config.GEMINI_API_KEY.startswith("AIza"):
        try:
            b64 = base64.b64encode(image_bytes).decode("ascii")
            prompt = (
                "Is this image inappropriate for a K-12 school chat (nudity, partial nudity, "
                "sexually suggestive, pornography, gore, or severe harassment)? "
                'Reply ONLY JSON: {"nsfw": true/false, "reason": "..."}'
            )
            r = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                params={"key": config.GEMINI_API_KEY},
                json={
                    "contents": [{
                        "parts": [
                            {"text": prompt},
                            {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                        ]
                    }]
                },
                timeout=10,
            )
            if r.status_code == 200:
                raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    if parsed.get("nsfw"):
                        return {"is_nsfw": True, "reason": f"Gemini Vision: {parsed.get('reason', 'nsfw')}", "provider": "gemini"}
                    return {"is_nsfw": False, "reason": "clean", "provider": "gemini"}
        except Exception as e:
            print(f"[moderation] Gemini image moderation failed: {e}")

    return None


def _pick_inspectable_file_id(message: telebot.types.Message) -> tuple[str | None, str]:
    """Return (telegram_file_id, media_kind) for photos, thumbnails, stickers, or image documents."""
    photos = getattr(message, "photo", None)
    if photos:
        # Prefer medium size (~320-800px) for fast download and inspection
        sorted_p = sorted(photos, key=lambda p: getattr(p, "file_size", 0) or 0)
        chosen = sorted_p[min(1, len(sorted_p) - 1)]
        return chosen.file_id, "photo"

    for attr in ("animation", "video", "video_note"):
        media = getattr(message, attr, None)
        if media:
            thumb = getattr(media, "thumbnail", None) or getattr(media, "thumb", None)
            if thumb:
                return thumb.file_id, f"{attr}_thumb"
            return None, attr

    sticker = getattr(message, "sticker", None)
    if sticker:
        if not getattr(sticker, "is_animated", False) and not getattr(sticker, "is_video", False):
            return sticker.file_id, "sticker"
        thumb = getattr(sticker, "thumbnail", None) or getattr(sticker, "thumb", None)
        if thumb:
            return thumb.file_id, "sticker_thumb"
        return None, "sticker"

    doc = getattr(message, "document", None)
    if doc:
        mime = (getattr(doc, "mime_type", "") or "").lower()
        fname = (getattr(doc, "file_name", "") or "").lower()
        if mime.startswith("image/") or fname.endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
            if (getattr(doc, "file_size", 0) or 0) <= 5_000_000:
                return doc.file_id, "image_doc"
        thumb = getattr(doc, "thumbnail", None) or getattr(doc, "thumb", None)
        if thumb:
            return thumb.file_id, "doc_thumb"
        return None, "document"

    return None, ""


def _inspect_media_detail(
    bot: telebot.TeleBot,
    message: telebot.types.Message,
    settings: dict,
    sender_is_admin: bool = False,
    chat_category: str = "",
) -> dict:
    """
    Inspect message media (photo, video, GIF, video_note, sticker, document).
    In Homework category groups, performs strictly $0-cost checks (pHash blocklist + Pillow CV)
    and flags inappropriate items for Admin approval instead of auto-deleting blindly.
    """
    clean = {
        "violating": False,
        "category": "",
        "reason": "",
        "file_id": "",
        "media_kind": "",
        "dhash": "",
        "pending_admin_approval": False,
    }
    has_media = any(
        getattr(message, attr, None)
        for attr in ("photo", "video", "animation", "video_note", "sticker", "document")
    )
    if not has_media:
        return clean

    is_homework_cat = str(chat_category or "").strip().lower() == "homework"

    # 1. Strict Media Lock mode (blocks non-admin media in locked chats, never in Homework)
    if settings.get("media_lock") and not sender_is_admin and not is_homework_cat:
        clean.update({"violating": True, "category": "media_lock", "reason": "Media sharing locked to admins only"})
        return clean

    if not settings.get("nude_proof", True):
        return clean

    # 2. Metadata checks (filename, sticker set name)
    doc = getattr(message, "document", None)
    if doc and getattr(doc, "file_name", None):
        if _MEDIA_NAME_NSFW_RE.search(doc.file_name):
            clean.update({
                "violating": True,
                "category": "nsfw_media",
                "reason": f"Unsafe document filename ({doc.file_name[:50]})",
                "file_id": getattr(doc, "file_id", "") or "",
                "media_kind": "document",
                "pending_admin_approval": is_homework_cat,
            })
            return clean

    sticker = getattr(message, "sticker", None)
    if sticker and getattr(sticker, "set_name", None):
        if _MEDIA_NAME_NSFW_RE.search(sticker.set_name):
            clean.update({
                "violating": True,
                "category": "nsfw_media",
                "reason": f"Unsafe sticker pack ({sticker.set_name[:50]})",
                "file_id": getattr(sticker, "file_id", "") or "",
                "media_kind": "sticker",
                "pending_admin_approval": is_homework_cat,
            })
            return clean

    # Non-admins shouldn't send hidden spoiler media in a K-12 group
    if not sender_is_admin and getattr(message, "has_media_spoiler", False):
        fid, mk = _pick_inspectable_file_id(message)
        clean.update({
            "violating": True,
            "category": "nsfw_media",
            "reason": "Spoiler-masked media flagged in K-12 chat",
            "file_id": fid or "",
            "media_kind": mk or "photo",
            "pending_admin_approval": is_homework_cat,
        })
        return clean

    # In Homework Mode, allow PDF & school document files (unless image or unsafe filename)
    homework_mode = bool(settings.get("homework_mode", False)) or is_homework_cat
    if homework_mode and doc is not None:
        mime = (getattr(doc, "mime_type", "") or "").lower()
        fname = (getattr(doc, "file_name", "") or "").lower()
        is_school_doc = (
            mime == "application/pdf"
            or mime.startswith("text/")
            or "wordprocessingml" in mime
            or "spreadsheetml" in mime
            or "presentationml" in mime
            or mime == "application/msword"
            or fname.endswith((".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".txt"))
        )
        if is_school_doc:
            return clean

    # 3. Pixel / pHash / Optional Vision check
    file_id, media_kind = _pick_inspectable_file_id(message)
    if not file_id:
        return clean

    try:
        file_info = bot.get_file(file_id)
        image_bytes = bot.download_file(file_info.file_path)
    except Exception as e:
        print(f"[moderation] download media ({media_kind}) failed: {e}")
        return clean

    img_dhash, _ = phash.compute_image_hashes(image_bytes)
    if img_dhash and not sender_is_admin:
        for known_bad in sheets.get_nsfw_phashes():
            if phash.hamming_distance(img_dhash, known_bad) <= 7:
                clean.update({
                    "violating": True,
                    "category": "nsfw_media",
                    "reason": f"Matched blocked NSFW media hash ({media_kind}, 0-cost pHash)",
                    "file_id": file_id,
                    "media_kind": media_kind,
                    "dhash": img_dhash,
                    "pending_admin_approval": is_homework_cat,
                })
                return clean

    # Strictly $0-cost inside Homework category groups (no paid cloud APIs on student homework)
    if not is_homework_cat:
        cloud_res = check_image_nsfw_cloud(image_bytes)
        if cloud_res is not None:
            if cloud_res["is_nsfw"]:
                clean.update({
                    "violating": True,
                    "category": "nsfw_media",
                    "reason": cloud_res["reason"],
                    "file_id": file_id,
                    "media_kind": media_kind,
                    "dhash": img_dhash,
                    "pending_admin_approval": False,
                })
                return clean
            return clean

    # Built-in 0-cost Pillow local skin-exposure analyzer
    if not sender_is_admin:
        heur = analyze_image_nudity_heuristic(image_bytes, homework_mode=homework_mode)
        if heur["is_nsfw_suspect"]:
            clean.update({
                "violating": True,
                "category": "nsfw_media",
                "reason": f"0-cost auto screen flagged {media_kind} (skin={heur['skin_ratio']}, center={heur['center_skin_ratio']})",
                "file_id": file_id,
                "media_kind": media_kind,
                "dhash": img_dhash,
                "pending_admin_approval": is_homework_cat,
            })
            return clean

    return clean


def detect_nsfw_media(
    bot: telebot.TeleBot,
    message: telebot.types.Message,
    settings: dict,
    sender_is_admin: bool = False,
) -> tuple[bool, str, str]:
    """Backwards-compatible 3-tuple wrapper around _inspect_media_detail."""
    det = _inspect_media_detail(bot, message, settings, sender_is_admin=sender_is_admin)
    return det["violating"], det["category"], det["reason"]


# ─── Orchestration & Enforcement ──────────────────────────────────────────────

def evaluate_message(bot: telebot.TeleBot, message: telebot.types.Message) -> dict:
    """
    Evaluate a group/supergroup/channel message against K-12 safety rules.
    Returns dict:
      {
        'violating': bool,
        'category': 'link'|'harassment'|'nsfw_text'|'banned_word'|'nsfw_media'|'media_lock'|'',
        'reason': str,
        'sender_is_admin': bool,
        'settings': dict,
        'chat_category': str,
        'pending_admin_approval': bool,
        'media_info': dict,
      }
    """
    chat_id = message.chat.id
    chat_type = getattr(message.chat, "type", "group")
    chat_title = getattr(message.chat, "title", None) or str(chat_id)

    # Ignore bot's own messages
    from_user = getattr(message, "from_user", None)
    bot_id = security.get_bot_id(bot)
    if from_user and bot_id and from_user.id == bot_id:
        return {
            "violating": False,
            "category": "",
            "reason": "",
            "sender_is_admin": True,
            "settings": {},
            "chat_category": "",
            "pending_admin_approval": False,
            "media_info": {},
        }

    sheets.register_monitored_chat(chat_id, chat_title, chat_type, "active")
    chat_category = sheets.get_chat_category(chat_id)
    settings = sheets.get_chat_mod_settings(chat_id)
    sender_is_admin = security.is_chat_admin(bot, chat_id, message=message)

    # 1. Links: Admins only!
    if settings.get("links_admin_only", True) and not sender_is_admin:
        has_link, detail = detect_links(message)
        if has_link:
            return {
                "violating": True,
                "category": "link",
                "reason": f"Non-admin link blocked ({detail})",
                "sender_is_admin": False,
                "settings": settings,
                "chat_category": chat_category,
                "pending_admin_approval": False,
                "media_info": {},
            }

    # 2. Text / Caption / Quote / Poll bilingual harassment & NSFW text check
    if settings.get("harassment_proof", True):
        text_parts = [
            getattr(message, "text", None) or "",
            getattr(message, "caption", None) or "",
            getattr(getattr(message, "quote", None), "text", None) or "",
        ]
        poll = getattr(message, "poll", None)
        if poll:
            if getattr(poll, "question", None):
                text_parts.append(poll.question)
            for opt in (getattr(poll, "options", None) or []):
                if getattr(opt, "text", None):
                    text_parts.append(opt.text)
        combined_text = "\n".join(p for p in text_parts if p.strip())
        # Enforce strictly for non-admins; for admins/channels, enforce only explicit NSFW/slurs if desired
        if combined_text and not sender_is_admin:
            custom_words = sheets.get_custom_banned_words()
            allowed_words = sheets.get_custom_allowed_words()
            hit, cat, reason = detect_violating_text(
                combined_text, custom_words=custom_words, allowed_words=allowed_words
            )
            if hit:
                return {
                    "violating": True,
                    "category": cat,
                    "reason": reason,
                    "sender_is_admin": False,
                    "settings": settings,
                    "chat_category": chat_category,
                    "pending_admin_approval": False,
                    "media_info": {},
                }
        elif combined_text and sender_is_admin:
            # Allow admins to run moderation management/test commands containing target terms
            cmd_head = combined_text.lstrip().split()[0].split("@")[0].lower() if combined_text.strip() else ""
            if cmd_head not in ("/banword", "/unbanword", "/allowword", "/unallowword", "/test_mod"):
                allowed_words = sheets.get_custom_allowed_words()
                hit, cat, reason = detect_violating_text(
                    combined_text, custom_words=None, allowed_words=allowed_words, use_cloud_ai=False
                )
                if hit and cat == "nsfw_text":
                    return {
                        "violating": True,
                        "category": cat,
                        "reason": reason,
                        "sender_is_admin": True,
                        "settings": settings,
                        "chat_category": chat_category,
                        "pending_admin_approval": False,
                        "media_info": {},
                    }

    # 3. Nude-proof media check (0-cost in Homework groups with deferred Admin approval!)
    media_det = _inspect_media_detail(
        bot,
        message,
        settings,
        sender_is_admin=sender_is_admin,
        chat_category=chat_category,
    )
    if media_det["violating"]:
        return {
            "violating": True,
            "category": media_det["category"],
            "reason": media_det["reason"],
            "sender_is_admin": sender_is_admin,
            "settings": settings,
            "chat_category": chat_category,
            "pending_admin_approval": media_det["pending_admin_approval"],
            "media_info": media_det,
        }

    return {
        "violating": False,
        "category": "",
        "reason": "",
        "sender_is_admin": sender_is_admin,
        "settings": settings,
        "chat_category": chat_category,
        "pending_admin_approval": False,
        "media_info": {},
    }


def _format_user_mention(message: telebot.types.Message) -> tuple[int | None, str, str]:
    from_user = getattr(message, "from_user", None)
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat and (not from_user or from_user.id == 136817688):
        title = html.escape(getattr(sender_chat, "title", None) or "Channel")
        return None, title, f"<b>{title}</b>"
    if from_user:
        uid = from_user.id
        uname = from_user.username or from_user.first_name or str(uid)
        display = html.escape(from_user.first_name or uname)
        return uid, uname, f'<a href="tg://user?id={uid}">{display}</a>'
    return None, "Unknown", "Member"


def _admin_recipient_ids() -> set[int]:
    """Gather all ENV SUPER_ADMIN IDs + active sheet Admin IDs."""
    ids: set[int] = set(config.ADMIN_IDS)
    try:
        for adm in sheets.get_admins(active_only=True):
            uid_s = str(adm.get("Admin User ID", "")).strip()
            if uid_s.lstrip("-").isdigit():
                ids.add(int(uid_s))
    except Exception:
        pass
    return ids


def enforce_moderation(bot: telebot.TeleBot, message: telebot.types.Message, eval_result: dict) -> bool:
    """
    Execute deletion or Homework-group deferred Admin-approval reporting, strike tracking,
    optional mute, chat warning, Safety Reports creation, and admin alerts.
    Returns True if the message was acted upon.
    """
    if not eval_result.get("violating"):
        return False

    chat_id = message.chat.id
    chat_type = getattr(message.chat, "type", "group")
    chat_title = getattr(message.chat, "title", None) or str(chat_id)
    category = eval_result["category"]
    reason = eval_result["reason"]
    settings = eval_result.get("settings") or sheets.get_chat_mod_settings(chat_id)
    chat_cat = eval_result.get("chat_category") or sheets.get_chat_category(chat_id) or "General"
    media_info = eval_result.get("media_info") or {}
    pending_approval = bool(eval_result.get("pending_admin_approval"))

    uid, uname, mention = _format_user_mention(message)

    # Homework group suspected NSFW media -> Report to Admin FIRST; Admin approves deletion!
    if pending_approval and category == "nsfw_media":
        fid = media_info.get("file_id", "")
        mk = media_info.get("media_kind", "media")
        dhash = media_info.get("dhash", "")
        rid = sheets.create_safety_report(
            chat_id=chat_id,
            chat_title=chat_title,
            category=chat_cat,
            user_id=uid,
            username=uname,
            message_id=message.message_id,
            media_type=mk,
            file_id=fid,
            image_hash=dhash,
            reason=reason,
            status="Pending",
        )
        sheets.log_moderation_event(
            chat_id=chat_id,
            chat_title=chat_title,
            user_id=uid,
            username=uname,
            category=category,
            action=f"reported_pending:{rid}",
            reason=reason,
            snippet=f"[{mk}] msg:{message.message_id}",
        )
        alert = (
            f"🚨 <b>Homework Group Media သံသယ သတင်းပို့ချက် ({rid})</b>\n"
            f"─────────────────────\n"
            f"💬 Group: <b>{html.escape(chat_title)}</b> (<code>{chat_id}</code>)\n"
            f"👤 ပေးပို့သူ: {html.escape(uname)} (<code>{uid or 'unknown'}</code>)\n"
            f"📎 Media: <code>{html.escape(mk)}</code> | Msg ID: <code>{message.message_id}</code>\n"
            f"📝 အကြောင်းရင်း: {html.escape(reason)}\n\n"
            f"Admin မှ အတည်ပြုပေးပါက ဤ Media ကို Group ထဲမှ ချက်ချင်း ဖျက်သိမ်းပေးပါမည် 👇"
        )
        kb = telebot.types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            telebot.types.InlineKeyboardButton("🗑️ ဖျက်သိမ်းရန် အတည်ပြုမည် (Delete Media)", callback_data=f"rep_del:{rid}"),
            telebot.types.InlineKeyboardButton("✅ ဘေးကင်းသည် (Dismiss)", callback_data=f"rep_ok:{rid}"),
        )
        for admin_id in _admin_recipient_ids():
            if admin_id != chat_id:
                try:
                    if fid and mk in ("photo", "image_doc", "animation_thumb", "video_thumb", "sticker_thumb"):
                        bot.send_photo(admin_id, fid, caption=alert, parse_mode="HTML", reply_markup=kb)
                    else:
                        bot.send_message(admin_id, alert, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    try:
                        bot.send_message(admin_id, alert, parse_mode="HTML", reply_markup=kb)
                    except Exception:
                        pass
        return True

    # 1. Delete violating message immediately (non-Homework or explicit text/links)
    deleted = False
    try:
        bot.delete_message(chat_id, message.message_id)
        deleted = True
    except Exception as e:
        print(f"[moderation] delete_message failed in {chat_id}: {e}")

    action_notes = ["deleted" if deleted else "delete_failed"]

    # 2. If spoofed external channel in a group, ban that sender_chat
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat and not eval_result.get("sender_is_admin") and chat_type in ("group", "supergroup"):
        try:
            bot.ban_chat_sender_chat(chat_id, sender_chat.id)
            action_notes.append("banned_sender_chat")
        except Exception as e:
            print(f"[moderation] ban_chat_sender_chat failed: {e}")

    # 3. Strike tracking & auto-mute (for non-admin members in groups/supergroups)
    strikes = 0
    muted = False
    if uid is not None and not eval_result.get("sender_is_admin") and chat_type in ("group", "supergroup"):
        strikes = state.add_strike(chat_id, uid)
        mute_threshold = int(settings.get("auto_mute_strikes", config.MOD_AUTO_MUTE_STRIKES) or 0)
        should_mute = (
            (category == "nsfw_media" and mute_threshold > 0)
            or (mute_threshold > 0 and strikes >= mute_threshold)
        )
        if should_mute:
            try:
                until_ts = int(time.time()) + (config.MOD_MUTE_MINUTES * 60)
                perms = telebot.types.ChatPermissions(can_send_messages=False)
                bot.restrict_chat_member(chat_id, uid, permissions=perms, until_date=until_ts)
                muted = True
                action_notes.append(f"muted_{config.MOD_MUTE_MINUTES}m")
            except Exception as e:
                print(f"[moderation] restrict_chat_member failed in {chat_id}: {e}")

    # 4. Warning message in group (rate-limited to prevent flood; never spam channels)
    if chat_type in ("group", "supergroup") and settings.get("warn_in_chat", True):
        key = (chat_id, uid or 0)
        now = time.time()
        last_warn = _warn_cooldowns.get(key, 0.0)
        if (now - last_warn) >= config.MOD_WARN_COOLDOWN_SECONDS:
            _warn_cooldowns[key] = now
            if category == "link":
                warn_tpl = MSG.MOD_WARN_LINK
            elif category in ("nsfw_media", "nsfw_text"):
                warn_tpl = MSG.MOD_WARN_NSFW
            elif category == "media_lock":
                warn_tpl = MSG.MOD_WARN_MEDIA_LOCK
            else:
                warn_tpl = MSG.MOD_WARN_HARASSMENT

            warn_text = warn_tpl.format(mention=mention, strikes=max(strikes, 1))
            if muted:
                warn_text += "\n\n" + MSG.MOD_MUTED_NOTICE.format(
                    mention=mention, minutes=config.MOD_MUTE_MINUTES
                )
            try:
                bot.send_message(chat_id, warn_text, parse_mode="HTML")
            except Exception as e:
                print(f"[moderation] send warning failed in {chat_id}: {e}")

    # 5. Audit log to Google Sheets (+ record media removals in Safety Reports)
    snippet = (getattr(message, "text", None) or getattr(message, "caption", None) or f"[{category}]")
    action_str = ", ".join(action_notes)
    sheets.log_moderation_event(
        chat_id=chat_id,
        chat_title=chat_title,
        user_id=uid,
        username=uname,
        category=category,
        action=action_str,
        reason=reason,
        snippet=snippet,
    )

    rid = ""
    if category in ("nsfw_media", "nsfw_text"):
        rid = sheets.create_safety_report(
            chat_id=chat_id,
            chat_title=chat_title,
            category=chat_cat,
            user_id=uid,
            username=uname,
            message_id=message.message_id,
            media_type=media_info.get("media_kind", category),
            file_id=media_info.get("file_id", ""),
            image_hash=media_info.get("dhash", ""),
            reason=reason,
            status="Auto-Removed" if deleted else "Pending",
        )
        if media_info.get("dhash") and deleted:
            sheets.add_nsfw_phash(media_info["dhash"])

    # 6. Notify school admins in Burmese on NSFW or mute events
    if category in ("nsfw_media", "nsfw_text") or muted:
        cat_mm = {
            "nsfw_media": "🔞 မသင့်လျော်သော ပုံ/မီဒီယာ",
            "nsfw_text": "🔞 မသင့်လျော်သော စာသား",
            "harassment": "🗣️ ဆဲဆို/နှောင့်ယှက်မှု",
            "link": "🔗 ခွင့်ပြုချက်မရှိသော Link",
            "banned_word": "🚫 တားမြစ်စကားလုံး",
        }.get(category, category)
        rep_note = f"\n🆔 Report ID: <code>{rid}</code>" if rid else ""
        alert = (
            f"🚨 <b>K-12 လုံခြုံရေး သတိပေးချက်</b>{rep_note}\n"
            f"💬 Group/Channel: {html.escape(chat_title)} (<code>{chat_id}</code>)\n"
            f"👤 ပေးပို့သူ: {html.escape(uname)} (<code>{uid or 'channel'}</code>)\n"
            f"🏷️ အမျိုးအစား: {cat_mm}\n"
            f"📝 အကြောင်းရင်း: {html.escape(reason)}\n"
            f"⚡ ဆောင်ရွက်ချက်: <code>{action_str}</code>"
        )
        for admin_id in _admin_recipient_ids():
            if admin_id != chat_id:
                try:
                    bot.send_message(admin_id, alert, parse_mode="HTML")
                except Exception:
                    pass

    return True


def approve_report_removal(
    bot: telebot.TeleBot,
    report_id: str,
    admin_name: str,
    admin_id: int | str | None = None,
) -> tuple[bool, str]:
    """
    Admin approves removing reported media from a group/channel:
      - Deletes message_id from target chat_id
      - Learns image dHash in mod_nsfw_phashes ($0-cost future auto-detection)
      - Increments sender strike + logs in Moderation Logs, Safety Reports & Admin Logs
    """
    rep = sheets.get_safety_report_by_id(report_id)
    if not rep:
        return False, "❌ Report မှတ်တမ်း မတွေ့ရှိပါ။"
    cur_st = str(rep.get("Status", "")).strip()
    if cur_st in ("Removed", "Dismissed"):
        return False, f"ℹ️ Report <code>{html.escape(report_id)}</code> ကို <b>{html.escape(cur_st)}</b> အဖြစ် ဆောင်ရွက်ပြီးသား ဖြစ်ပါသည်။"

    chat_id_s = str(rep.get("Chat ID", "")).strip()
    msg_id_s = str(rep.get("Message ID", "")).strip()
    uid_s = str(rep.get("User ID", "")).strip()
    uname = str(rep.get("Username", "") or uid_s)
    chat_title = str(rep.get("Chat Title", "") or chat_id_s)
    img_hash = str(rep.get("Image Hash", "")).strip()

    deleted = False
    del_err = ""
    if chat_id_s.lstrip("-").isdigit() and msg_id_s.isdigit():
        cid = int(chat_id_s)
        mid = int(msg_id_s)
        try:
            bot.delete_message(cid, mid)
            deleted = True
        except Exception as e:
            del_err = str(e)[:80]

        if uid_s.isdigit():
            uid = int(uid_s)
            strikes = state.add_strike(cid, uid)
            try:
                mention = f'<a href="tg://user?id={uid}">{html.escape(uname)}</a>'
                bot.send_message(
                    cid,
                    MSG.MOD_WARN_NSFW.format(mention=mention, strikes=strikes),
                    parse_mode="HTML",
                )
            except Exception:
                pass

    if img_hash:
        sheets.add_nsfw_phash(img_hash)

    sheets.resolve_safety_report(report_id, "Removed", admin_name)
    sheets.log_moderation_event(
        chat_id=int(chat_id_s) if chat_id_s.lstrip("-").isdigit() else 0,
        chat_title=chat_title,
        user_id=int(uid_s) if uid_s.isdigit() else None,
        username=uname,
        category="nsfw_media",
        action="admin_approved_delete" if deleted else f"resolved_removed({del_err})",
        reason=str(rep.get("Reason", "")),
        snippet=f"Report {report_id}",
    )
    sheets.log_admin_action(
        admin_id,
        admin_name,
        "APPROVE_REPORT_DELETE",
        f"{report_id} ({chat_title})",
        f"Msg {msg_id_s} | {rep.get('Media Type', '')}",
        "Deleted" if deleted else "Marked Removed",
    )
    note = "Group/Channel ထဲမှ ဖျက်သိမ်းပြီးပါပြီ ✅" if deleted else f"Report ကို Removed မှတ်သားပြီး ({html.escape(del_err or 'already deleted')})"
    return True, f"🗑️ <b>Report {html.escape(report_id)}</b> — {note}"


def dismiss_safety_report(
    report_id: str,
    admin_name: str,
    admin_id: int | str | None = None,
) -> tuple[bool, str]:
    """Mark a safety report Dismissed (safe homework media stays in group)."""
    rep = sheets.get_safety_report_by_id(report_id)
    if not rep:
        return False, "❌ Report မှတ်တမ်း မတွေ့ရှိပါ။"
    cur_st = str(rep.get("Status", "")).strip()
    if cur_st in ("Removed", "Dismissed"):
        return False, f"ℹ️ Report <code>{html.escape(report_id)}</code> ကို <b>{html.escape(cur_st)}</b> အဖြစ် ဆောင်ရွက်ပြီးသား ဖြစ်ပါသည်။"
    sheets.resolve_safety_report(report_id, "Dismissed", admin_name)
    sheets.log_admin_action(
        admin_id,
        admin_name,
        "DISMISS_REPORT",
        f"{report_id} ({rep.get('Chat Title', '')})",
        str(rep.get("Media Type", "")),
        "Dismissed",
    )
    return True, f"✅ <b>Report {html.escape(report_id)}</b> — ဘေးကင်းကြောင်း အတည်ပြု (Dismissed) ပြီးပါပြီ။"

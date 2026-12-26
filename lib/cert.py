"""
lib/cert.py — Generate personalized donation certificates as PDF.

Uses the blank certificate template (Monthly Donor Certi/25.png) and
overlays three dynamic fields calibrated against Monthly Donor Certi/24.png:
  1. Recipient name   — large serif italic, centered in white name zone
  2. Donation amount  — sans-serif orange, baseline-aligned inside the
                        "for donating " ___ MMK "" gap
  3. Certificate date — serif italic, dark red, bottom center

Output: PDF bytes ready to send directly via bot.send_document().
"""
import hashlib
import hmac
import io
import os
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from PIL import Image, ImageDraw, ImageFont

try:
    import qrcode
except ImportError:  # pragma: no cover
    qrcode = None

# ─── Paths ────────────────────────────────────────────────────────────────────
_BASE_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEMPLATE    = os.path.join(_BASE_DIR, "Monthly Donor Certi", "25.png")
_FONT_DIR    = os.path.join(_BASE_DIR, "lib", "fonts")
_TNR_ITALIC  = os.path.join(_FONT_DIR, "timesi.ttf")
_TNR_BOLD    = os.path.join(_FONT_DIR, "timesbd.ttf")
_TNR_REGULAR = os.path.join(_FONT_DIR, "times.ttf")
_CALIBRI     = os.path.join(_FONT_DIR, "calibri.ttf")

_MMT_TZ = timezone(timedelta(hours=6, minutes=30))

# ─── Canvas constants (template 25.png is 6250 × 4419 px) ────────────────────
# Clear white name zone: y = 1766..2570, vertical center ≈ 2168
_NAME_CENTER_Y = 2168
_NAME_MAX_W    = 4200
_NAME_COLOR    = (35, 50, 120)     # dark navy

# Body line 1: 'for donating "       MMK " to Yesagyo Federal High School (Online)'
# Measured from 25.png: '"' ends at x=1959, 'MMK' starts at x=2492, baseline y=2654
_AMOUNT_X_START   = 1965
_AMOUNT_X_END     = 2486
_AMOUNT_MAX_W     = 455
_AMOUNT_BASELINE  = 2654
_AMOUNT_COLOR     = (235, 97, 12)  # exact orange matching template body text

# Date zone measured from 24.png: y = 3902..4052, baseline ~ 4025
_DATE_BASELINE = 4025
_DATE_COLOR    = (227, 38, 36)     # exact dark red matching 24.png

_VERIFY_BASE_URL = os.getenv(
    "CERT_VERIFY_BASE_URL",
    "https://donate-for-school.vercel.app/api/verify",
)


def _signing_secret() -> bytes:
    raw = os.getenv("BOT_TOKEN", "").strip() or os.getenv("WEBHOOK_SECRET", "").strip() or "yfhs-cert-verify-v1"
    return hashlib.sha256(f"cert-verify:{raw}".encode("utf-8")).digest()


def make_cert_signature(
    student_id: str,
    amount: str,
    date_text: str,
    tx_id: str = "",
) -> str:
    """Create a 16-hex HMAC-SHA256 tamper-proof signature for a certificate."""
    amt_norm = _format_amount(amount)
    payload = f"{(student_id or '').strip().upper()}|{amt_norm}|{(date_text or '').strip()}|{(tx_id or '').strip()}"
    return hmac.new(_signing_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def verify_cert_signature(
    student_id: str,
    amount: str,
    date_text: str,
    tx_id: str,
    sig: str,
) -> bool:
    """Verify certificate verification QR parameters in constant time."""
    if not sig or len(sig.strip()) < 16:
        return False
    expected = make_cert_signature(student_id, amount, date_text, tx_id=tx_id)
    return hmac.compare_digest(expected, sig.strip().lower())


def build_verify_url(
    student_id: str,
    amount: str,
    date_text: str,
    tx_id: str = "",
    recipient: str = "",
) -> str:
    """Build signed QR verification URL embedded onto generated PDF certificates."""
    amt_norm = _format_amount(amount)
    sig = make_cert_signature(student_id, amt_norm, date_text, tx_id=tx_id)
    params = {
        "sid": (student_id or "-").strip(),
        "amt": amt_norm,
        "dt": (date_text or "").strip(),
        "sig": sig,
    }
    if tx_id:
        params["tx"] = str(tx_id).strip()
    if recipient:
        params["name"] = str(recipient).strip()[:64]
    return f"{_VERIFY_BASE_URL}?{urlencode(params)}"


def _draw_qr_badge(
    img: Image.Image,
    verify_url: str,
    code_label: str = "",
):
    """Draw a framed scannable QR verification badge in clean white bottom-right space (x=5040, y=2760)."""
    if qrcode is None or not verify_url:
        return
    try:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=2,
        )
        qr.add_data(verify_url)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="#1B2A5B", back_color="white").convert("RGB")
        qr_size = 310
        qr_img = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)

        box_x0, box_y0 = 5040, 2750
        pad = 22
        box_w = qr_size + pad * 2
        box_h = qr_size + pad * 2 + 54
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle(
            [box_x0, box_y0, box_x0 + box_w, box_y0 + box_h],
            radius=18,
            fill=(255, 255, 255),
            outline=(180, 146, 76),
            width=3,
        )
        img.paste(qr_img, (box_x0 + pad, box_y0 + pad))

        lbl_font_path = _CALIBRI if os.path.exists(_CALIBRI) else _TNR_BOLD
        lbl_font = ImageFont.truetype(lbl_font_path, size=24)
        sub_font = ImageFont.truetype(lbl_font_path, size=19)
        cx = box_x0 + box_w // 2
        draw.text((cx, box_y0 + pad + qr_size + 14), "SCAN TO VERIFY", fill=(35, 50, 120), font=lbl_font, anchor="mm")
        if code_label:
            draw.text((cx, box_y0 + pad + qr_size + 40), code_label[:22], fill=(100, 110, 130), font=sub_font, anchor="mm")
    except Exception as e:
        print(f"[cert] QR draw skipped: {e}")


def _ordinal_suffix(day: int) -> str:
    """Return '1st', '2nd', '3rd', '4th' ... '31st'."""
    if 11 <= day <= 13:
        return f"{day}th"
    return f"{day}{['th', 'st', 'nd', 'rd', 'th'][min(day % 10, 4)]}"


def _format_date(date_str: str) -> str:
    """
    Parse various date formats and return formatted certificate date string.
    Accepts: '2026-08-12 01:19:00 PM MMT', '2026-08-12', '12/08/2026', or empty.
    Returns: '12th  August, 2026'
    """
    s = (date_str or "").strip()
    if s:
        # 1. YYYY-MM-DD prefix
        m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if m_iso:
            try:
                dt = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
                return f"{_ordinal_suffix(dt.day)}  {dt.strftime('%B, %Y')}"
            except ValueError:
                pass

        # 2. DD/MM/YYYY or DD-MM-YYYY prefix
        m_dmy = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
        if m_dmy:
            try:
                dt = datetime(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
                return f"{_ordinal_suffix(dt.day)}  {dt.strftime('%B, %Y')}"
            except ValueError:
                pass

        # 3. '12 August 2026' / '12 Aug 2026'
        for fmt in ("%d %B %Y", "%d %b %Y", "%d %B, %Y", "%d %b, %Y"):
            try:
                dt = datetime.strptime(s[:24].strip(), fmt)
                return f"{_ordinal_suffix(dt.day)}  {dt.strftime('%B, %Y')}"
            except ValueError:
                continue

    now = datetime.now(_MMT_TZ)
    return f"{_ordinal_suffix(now.day)}  {now.strftime('%B, %Y')}"


def _format_amount(amount_str: str) -> str:
    """Format amount as comma-separated integer string e.g. '50,000'."""
    cleaned = re.sub(r"[^\d.]", "", str(amount_str or ""))
    if not cleaned:
        return str(amount_str or "0")
    try:
        return f"{int(float(cleaned)):,}"
    except (ValueError, TypeError):
        return str(amount_str)


def _has_myanmar(text: str) -> bool:
    return any("\u1000" <= ch <= "\u109f" or "\uaa60" <= ch <= "\uaa7f" for ch in text)


def _find_myanmar_font() -> str | None:
    """Locate a Myanmar-capable font if installed locally or bundled in lib/fonts."""
    candidates = [
        os.path.join(_FONT_DIR, "NotoSansMyanmar-Regular.ttf"),
        os.path.join(_FONT_DIR, "Padauk-Regular.ttf"),
        os.path.join(_FONT_DIR, "Pyidaungsu.ttf"),
        r"C:\Windows\Fonts\mmrtext.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansMyanmar-Regular.ttf",
        "/usr/share/fonts/truetype/padauk/Padauk-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _strip_unsupported_chars(text: str, font_path: str) -> str:
    """Remove characters (such as emojis) that have no glyph in font_path to avoid tofu boxes."""
    try:
        probe = ImageFont.truetype(font_path, size=48)
        undef_bytes = bytes(probe.getmask("\uffff"))
        kept = []
        for ch in text:
            if ch.isspace():
                kept.append(ch)
                continue
            mask = probe.getmask(ch)
            if mask.size[0] > 0 and bytes(mask) != undef_bytes:
                kept.append(ch)
        cleaned = re.sub(r"\s+", " ", "".join(kept)).strip()
        return cleaned
    except Exception:
        return text.strip()


def _select_name_font_and_text(raw_name: str, fallback_name: str = "Valued Donor") -> tuple[str, str]:
    """Select an appropriate font path and glyph-safe display string for the recipient name."""
    name = (raw_name or "").strip()
    if name and _has_myanmar(name):
        mm_font = _find_myanmar_font()
        if mm_font:
            cleaned = _strip_unsupported_chars(name, mm_font)
            if cleaned:
                return mm_font, cleaned

    cleaned = _strip_unsupported_chars(name, _TNR_ITALIC)
    if cleaned:
        return _TNR_ITALIC, cleaned

    fb_clean = _strip_unsupported_chars(fallback_name, _TNR_ITALIC)
    return _TNR_ITALIC, fb_clean or "Valued Donor"


def render_certificate_image(
    name: str,
    amount: str,
    date_str: str = "",
    fallback_name: str = "Valued Donor",
    student_id: str = "",
    tx_id: str = "",
) -> Image.Image:
    """
    Render the Certificate of Appreciation onto a copy of the template and return a PIL Image,
    complete with Name, Amount, Date, and signed Tamper-Proof QR Verification Code.
    """
    img = Image.open(_TEMPLATE).convert("RGB")
    draw = ImageDraw.Draw(img)
    W, _H = img.size

    # ── 1. NAME — centered in clear white space y=1766..2570 ─────────────────
    name_font_path, name_text = _select_name_font_and_text(name, fallback_name=fallback_name)
    name_font = None
    chosen_size = 400
    for size in [400, 360, 320, 280, 240, 200, 160]:
        name_font = ImageFont.truetype(name_font_path, size=size)
        bb = draw.textbbox((0, 0), name_text, font=name_font)
        tw = bb[2] - bb[0]
        chosen_size = size
        if tw <= _NAME_MAX_W:
            break

    draw.text((W // 2, _NAME_CENTER_Y), name_text, fill=_NAME_COLOR, font=name_font, anchor="mm")
    print(f"[cert] Name '{name_text}' size={chosen_size} at ({W // 2},{_NAME_CENTER_Y})")

    # ── 2. AMOUNT — Calibri, orange, baseline-aligned in " ___ MMK " gap ──────
    amount_text = _format_amount(amount)
    amt_font_path = _CALIBRI if os.path.exists(_CALIBRI) else _TNR_BOLD
    amt_font = None
    amt_size = 110
    for size in [110, 102, 94, 86, 78, 70, 62]:
        amt_font = ImageFont.truetype(amt_font_path, size=size)
        bb_a = draw.textbbox((0, 0), amount_text, font=amt_font)
        aw = bb_a[2] - bb_a[0]
        amt_size = size
        if aw <= _AMOUNT_MAX_W:
            break

    x_amount_center = (_AMOUNT_X_START + _AMOUNT_X_END) // 2
    draw.text(
        (x_amount_center, _AMOUNT_BASELINE),
        amount_text,
        fill=_AMOUNT_COLOR,
        font=amt_font,
        anchor="ms",
    )
    print(f"[cert] Amount '{amount_text}' size={amt_size} at ({x_amount_center},{_AMOUNT_BASELINE})")

    # ── 3. DATE — Times New Roman Italic, dark red, bottom center ────────────
    date_text = _format_date(date_str)
    date_font = ImageFont.truetype(_TNR_ITALIC, size=145)
    draw.text((W // 2, _DATE_BASELINE), date_text, fill=_DATE_COLOR, font=date_font, anchor="ms")
    print(f"[cert] Date '{date_text}' at ({W // 2},{_DATE_BASELINE})")

    # ── 4. VERIFICATION QR BADGE — Signed URL in clean right corner ──────────
    sid_for_qr = (student_id or fallback_name or name_text).strip()
    verify_url = build_verify_url(
        student_id=sid_for_qr,
        amount=amount_text,
        date_text=date_text,
        tx_id=tx_id,
        recipient=name_text,
    )
    sig_short = make_cert_signature(sid_for_qr, amount_text, date_text, tx_id=tx_id)[:8].upper()
    _draw_qr_badge(img, verify_url, code_label=f"ID: {sid_for_qr} • #{sig_short}")

    return img


def generate_certificate_pdf(
    name: str,
    amount: str,
    date_str: str = "",
    fallback_name: str = "Valued Donor",
    student_id: str = "",
    tx_id: str = "",
) -> bytes:
    """
    Generate a Certificate of Appreciation PDF with embedded Verification QR code.

    Args:
        name:          Recipient name (Telegram display name or custom name).
        amount:        Donation amount as string e.g. '50000' or '50,000'.
        date_str:      Optional date string from OCR or submission timestamp.
        fallback_name: Fallback Latin name (e.g. Student ID) if name has only emojis/non-renderable chars.
        student_id:    Optional Student ID used inside the signed QR verification URL.
        tx_id:         Optional Transaction ID used inside the signed QR verification URL.

    Returns:
        PDF bytes. On failure, returns empty bytes.
    """
    try:
        img = render_certificate_image(
            name,
            amount,
            date_str,
            fallback_name=fallback_name,
            student_id=student_id,
            tx_id=tx_id,
        )
        buf = io.BytesIO()
        img.save(buf, format="PDF", resolution=150)
        buf.seek(0)
        return buf.read()
    except Exception as e:
        print(f"[cert] generate_certificate_pdf failed: {e}")
        return b""

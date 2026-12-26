"""
lib/phash.py — Zero-cost Perceptual Image Hashing (dHash + Center-Crop dHash)
and Anti-Edit Integrity Checks for Donation Receipts & K-12 Media Moderation.

Why pHash/dHash instead of MD5/SHA256?
  Cryptographic hashes change completely if a user crops 1 pixel, adds text,
  draws over a Transaction ID, or re-compresses a JPG. Perceptual dHash measures
  the structural horizontal brightness gradients across a downsampled 9x8 grid
  so cropped/edited copies stay within small Hamming distance (<= 8 bits out of 64).
"""
import io
from PIL import Image, ExifTags

_EDIT_SOFTWARE_MARKERS = (
    "photoshop",
    "gimp",
    "picsart",
    "canva",
    "snapseed",
    "pixellab",
    "lightroom",
    "remini",
    "affinity",
    "pixelmator",
    "fotor",
    "meitu",
    "ibis",
    "sketchbook",
)


def _dhash_from_pil(im: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash hex string from a PIL Image."""
    gray = im.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    px = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
    bits = 0
    row_w = hash_size + 1
    for y in range(hash_size):
        row_off = y * row_w
        for x in range(hash_size):
            bits = (bits << 1) | (1 if px[row_off + x] > px[row_off + x + 1] else 0)
    return f"{bits:0{(hash_size * hash_size) // 4}x}"


def compute_image_hashes(image_bytes: bytes) -> tuple[str, str]:
    """
    Compute (full_dhash_hex, center_crop_dhash_hex) at $0 API cost.
    Center crop trims 12.5% off all 4 sides to catch border/crop tampering.
    Returns ("", "") gracefully if bytes are not a valid image (e.g. unit test stubs).
    """
    if not image_bytes or len(image_bytes) < 32:
        return "", ""
    try:
        im = Image.open(io.BytesIO(image_bytes))
        w, h = im.size
        if w < 16 or h < 16:
            return "", ""
        full_h = _dhash_from_pil(im)
        cx0, cy0 = max(1, int(w * 0.125)), max(1, int(h * 0.125))
        cx1, cy1 = min(w - 1, int(w * 0.875)), min(h - 1, int(h * 0.875))
        if cx1 - cx0 >= 12 and cy1 - cy0 >= 12:
            center_h = _dhash_from_pil(im.crop((cx0, cy0, cx1, cy1)))
        else:
            center_h = full_h
        return full_h, center_h
    except Exception:
        return "", ""


def hamming_distance(hex_a: str, hex_b: str) -> int:
    """Bitwise Hamming distance between two equal-length hex hashes."""
    if not hex_a or not hex_b or len(hex_a) != len(hex_b):
        return 64
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except ValueError:
        return 64


def detect_editor_metadata(image_bytes: bytes) -> list[str]:
    """Inspect image info/EXIF metadata for common photo-editing software signatures."""
    flags: list[str] = []
    if not image_bytes:
        return flags
    try:
        im = Image.open(io.BytesIO(image_bytes))
        meta_strings: list[str] = []
        for k, v in (getattr(im, "info", None) or {}).items():
            meta_strings.append(f"{k}:{v}")
        try:
            exif = im.getexif()
            for tag_id, val in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                if tag_name in ("Software", "ProcessingSoftware", "Artist", "ImageDescription"):
                    meta_strings.append(f"{tag_name}:{val}")
        except Exception:
            pass
        combined = " ".join(meta_strings).lower()
        matched = sorted({sw for sw in _EDIT_SOFTWARE_MARKERS if sw in combined})
        if matched:
            flags.append(f"Editor metadata detected ({', '.join(matched)})")
    except Exception:
        pass
    return flags


def analyze_receipt_integrity(
    image_bytes: bytes,
    entered_amount: str,
    extracted: dict,
    known_hashes: list[dict],
) -> dict:
    """
    Run full perceptual hash duplicate screening + anti-edit metadata/OCR check.

    `known_hashes`: list of dicts with {'dhash', 'center_dhash', 'tx_id', 'student_id'}.
    """
    full_h, center_h = compute_image_hashes(image_bytes)
    edit_flags = detect_editor_metadata(image_bytes)

    ss_amt = str(extracted.get("amount", "") or "").strip()
    tx_id = str(extracted.get("transaction_id", "") or "").strip()
    dt_str = str(extracted.get("date_time", "") or "").strip()
    if entered_amount and ss_amt and str(entered_amount).strip() != ss_amt:
        edit_flags.append(f"Amount mismatch (Entered {entered_amount} vs OCR {ss_amt})")
    if not tx_id and not dt_str:
        edit_flags.append("Missing TX ID & Timestamp (possible crop/blur)")

    is_dup = False
    best_dist = 64
    matched_tx = ""
    matched_sid = ""

    if full_h:
        for prev in known_hashes:
            p_full = str(prev.get("dhash", "") or "")
            p_ctr = str(prev.get("center_dhash", "") or "")
            d_full = hamming_distance(full_h, p_full) if p_full else 64
            d_ctr = hamming_distance(center_h, p_ctr) if (center_h and p_ctr) else 64
            d = min(d_full, d_ctr)
            if d < best_dist:
                best_dist = d
                matched_tx = str(prev.get("tx_id", "") or "")
                matched_sid = str(prev.get("student_id", "") or "")
            if d_full <= 8 or d_ctr <= 7:
                is_dup = True

    return {
        "dhash": full_h,
        "center_dhash": center_h,
        "is_duplicate_image": is_dup,
        "match_distance": best_dist if full_h and known_hashes else None,
        "matched_tx": matched_tx,
        "matched_sid": matched_sid,
        "edit_flags": edit_flags,
    }

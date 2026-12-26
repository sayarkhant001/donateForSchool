"""
lib/vision.py — Extract payment data from WavePay, KBZPay, and NUGPay screenshots
using OCR.space API and regex parsing.
"""
import re
from datetime import datetime, timedelta, timezone
import requests
from lib import config

_MMT_TZ = timezone(timedelta(hours=6, minutes=30))


def _clean_text(text: str) -> str:
    """Clean OCR text by removing extra spaces and normalizing newlines."""
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    return '\n'.join(lines)


def _extract_amount(text: str) -> str:
    # Find all amounts like 18,000.00 Ks / 50,000 MMK / 5000 Kyats
    amounts = re.findall(r'([\d,]+(?:\.\d+)?)\s*(?:Ks\.?|MMK|Kyats?)', text, re.IGNORECASE)
    valid_amounts = []
    for amt_str in amounts:
        try:
            val = float(amt_str.replace(',', ''))
        except ValueError:
            continue
        if val > 0:  # Ignore 0.00 fees
            valid_amounts.append((val, amt_str))

    if valid_amounts:
        # Return the largest amount found (often receipt has 0.00 fee and real amount)
        best = max(valid_amounts, key=lambda x: x[0])[1]
        return best.replace(',', '').split('.')[0]  # Return integer part

    # Fallback to looking for numbers near "Amount" or "Total"
    amount_match = re.search(r'(?:Amount|Total)\s*[:\n-]*\s*([\d,]+(?:\.\d+)?)', text, re.IGNORECASE)
    if amount_match:
        try:
            val = float(amount_match.group(1).replace(',', ''))
            if val > 0:
                return str(int(val))
        except ValueError:
            pass
    return ""


def _normalize_phone(raw: str) -> str:
    cleaned = re.sub(r'[\s\-]', '', raw)
    if cleaned.startswith('+95'):
        cleaned = '0' + cleaned[3:]
    elif cleaned.startswith('959') and len(cleaned) >= 11:
        cleaned = '0' + cleaned[2:]
    elif cleaned.startswith('9') and not cleaned.startswith('09'):
        cleaned = '0' + cleaned
    return cleaned


def _extract_all_accounts(text: str) -> list[str]:
    """Extract all candidate phone numbers (including masked) and NUGPay IDs."""
    accounts = []

    # NUGPay IDs: e.g. sayarkhant*nugpay.app or NUG123456
    for m in re.finditer(r'([a-zA-Z0-9._-]+\*nugpay\.app|NUG\d+)', text, re.IGNORECASE):
        val = m.group(1).strip()
        if val not in accounts:
            accounts.append(val)

    # Myanmar phone numbers (standard, +959, or partially masked like 09****7735)
    for m in re.finditer(r'(?<!\d)(?:\+?95\s*9|0?9)[\d\s\-*xX]{6,11}(?!\d)', text):
        raw = m.group(0).strip()
        # Must have at least 7 digits/mask chars after 09/9
        norm = _normalize_phone(raw)
        if 9 <= len(norm) <= 12 and norm not in accounts:
            accounts.append(norm)

    return accounts


def _extract_account(text: str) -> str:
    """
    Extract the most likely recipient ('to') account from OCR text.
    Checks lines near 'To'/'Receiver'/'Beneficiary' first; otherwise falls back
    to the last extracted account (since receipts typically list sender before receiver).
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.search(r'\b(to|receiver|beneficiary|recipient|transfer\s*to|credit)\b', line, re.IGNORECASE):
            window = " ".join(lines[i:i + 3])
            cands = _extract_all_accounts(window)
            if cands:
                return cands[0]

    all_cands = _extract_all_accounts(text)
    if all_cands:
        return all_cands[-1]
    return ""


def _is_phone_number(num: str) -> bool:
    if num.startswith('09') and 9 <= len(num) <= 11:
        return True
    if num.startswith('959') and 11 <= len(num) <= 13:
        return True
    if len(num) == 10 and num.startswith('9') and num[1] in '23456789':
        return True
    return False


def _extract_transaction_id(text: str) -> str:
    # 1. Explicit labeled Transaction / Reference ID first
    tx_match = re.search(
        r'(?:Transaction\s*(?:ID|No\.?)|Txn\s*(?:ID|No\.?)|Trans\s*No\.?|Ref(?:erence)?\s*(?:No\.?|ID)|Order\s*(?:ID|No\.?)|TID)\s*[:#\n-]*\s*([A-Za-z0-9]{6,24})',
        text,
        re.IGNORECASE,
    )
    if tx_match:
        cand = tx_match.group(1)
        if not _is_phone_number(cand):
            return cand

    # 2. Fallback: look for long numeric IDs (8 to 20 digits) excluding phone numbers
    numbers = re.findall(r'\b\d{8,20}\b', text)
    for num in numbers:
        if not _is_phone_number(num):
            return num

    return ""


def _extract_date_time(text: str) -> str:
    # Match: Day Month Year ... Hour:Minute AM/PM
    # e.g., "30 July 2026 • 12:19 PM"
    dt_match = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4}).*?(\d{1,2}):(\d{2})\s*(AM|PM|am|pm)', text)
    if dt_match:
        day, month_str, year, hour, minute, ampm = dt_match.groups()
        try:
            dt_obj = datetime.strptime(f"{day} {month_str[:3]} {year} {hour}:{minute} {ampm}", "%d %b %Y %I:%M %p")
            return dt_obj.strftime("%Y-%m-%d %I:%M:00 %p MMT")
        except ValueError:
            pass

    # Alternative format like 30/07/2026 12:19 or 2026-07-30 12:19
    dt_match = re.search(r'(\d{1,4})[/-](\d{1,2})[/-](\d{2,4}).*?(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*(AM|PM|am|pm))?', text, re.IGNORECASE)
    if dt_match:
        p1, p2, p3, hour, minute, ampm = dt_match.groups()
        if len(p1) == 4:
            year, month, day = p1, p2, p3
        else:
            day, month, year = p1, p2, p3
            if len(year) == 2:
                year = "20" + year
        try:
            if ampm:
                dt_obj = datetime.strptime(f"{day} {month} {year} {hour}:{minute} {ampm.upper()}", "%d %m %Y %I:%M %p")
            else:
                dt_obj = datetime.strptime(f"{day} {month} {year} {hour}:{minute}", "%d %m %Y %H:%M")
            return dt_obj.strftime("%Y-%m-%d %I:%M:00 %p MMT")
        except ValueError:
            pass

    # Fallback to returning raw matched date/time text
    dt_match = re.search(r'(\d{1,2}\s+[A-Za-z]+\s+\d{4}.*?\d{1,2}:\d{2}\s*(?:AM|PM|am|pm))', text)
    if dt_match:
        return dt_match.group(1).replace('\n', ' ')

    return ""


def _detect_payment_type(text: str) -> str:
    text_lower = text.lower()
    if 'wave' in text_lower or 'wavemoney' in text_lower or 'wave pay' in text_lower:
        return 'WavePay'
    elif 'kbz' in text_lower or 'kpay' in text_lower or 'kbzpay' in text_lower:
        return 'KBZPay'
    elif 'nug' in text_lower or 'nugpay' in text_lower:
        return 'NUGPay'
    return 'unknown'


def _detect_status(text: str) -> str:
    text_lower = text.lower()
    if any(k in text_lower for k in ('fail', 'reject', 'cancel', 'error', 'decline', 'unsuccessful')):
        return 'Failed'
    if any(k in text_lower for k in ('success', 'successful', 'received', 'complete', 'completed', 'done', 'paid')):
        return 'Success'
    return 'unknown'


def _error_result(msg: str) -> dict:
    return {
        "payment_type": "unknown",
        "status": "unknown",
        "amount": "",
        "from_account": "",
        "to_account": "",
        "found_accounts": [],
        "recipient_name": "",
        "transaction_id": "",
        "date_time": "",
        "error": msg,
    }


def parse_payment_text(raw_text: str) -> dict:
    """Parse raw OCR receipt text into structured payment fields."""
    clean_text_str = _clean_text(raw_text)
    payment_type = _detect_payment_type(clean_text_str)
    status = _detect_status(clean_text_str)
    amount = _extract_amount(clean_text_str)
    found_accounts = _extract_all_accounts(clean_text_str)
    account = _extract_account(clean_text_str)
    tx_id = _extract_transaction_id(clean_text_str)
    dt_str = _extract_date_time(clean_text_str)

    return {
        "payment_type": payment_type,
        "status": status,
        "amount": amount,
        "from_account": found_accounts[0] if len(found_accounts) > 1 else "",
        "to_account": account,
        "found_accounts": found_accounts,
        "recipient_name": "",
        "transaction_id": tx_id,
        "date_time": dt_str,
        "raw_text": clean_text_str,
    }


def extract_payment_info(image_bytes: bytes) -> dict:
    """
    Send screenshot to OCR.space API and extract payment fields via regex.
    """
    try:
        response = requests.post(
            'https://api.ocr.space/parse/image',
            files={'filename': ('receipt.jpg', image_bytes, 'image/jpeg')},
            data={
                'apikey': config.OCR_SPACE_API_KEY,
                'language': 'eng',
                'isOverlayRequired': False,
            },
            timeout=30,
        )

        response.raise_for_status()
        result = response.json()

        if result.get('IsErroredOnProcessing'):
            error_msgs = result.get('ErrorMessage', ['Unknown OCR error'])
            if isinstance(error_msgs, list):
                err_str = ', '.join(str(m) for m in error_msgs)
            else:
                err_str = str(error_msgs)
            return _error_result(f"OCR API Error: {err_str}")

        parsed_results = result.get('ParsedResults', [])
        if not parsed_results:
            return _error_result("OCR API returned no text")

        raw_text = parsed_results[0].get('ParsedText', '')
        parsed = parse_payment_text(raw_text)
        print(f"[vision] OCR Text: {parsed['raw_text'][:200]}...")
        return parsed

    except requests.exceptions.RequestException as e:
        return _error_result(f"OCR API Request failed: {e}")
    except Exception as e:
        return _error_result(f"Vision processing failed: {e}")


def parse_mmt_datetime(dt_str: str) -> datetime | None:
    """Parse an OCR-extracted timestamp string into a timezone-aware MMT datetime."""
    txt = (dt_str or "").strip()
    if not txt:
        return None
    cleaned = re.sub(r"\s+(MMT|UTC\+6:30|GMT\+6:30)\s*$", "", txt, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"[•,|]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    formats = (
        "%Y-%m-%d %I:%M:%S %p",
        "%Y-%m-%d %I:%M %p",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d %b %Y %I:%M:%S %p",
        "%d %b %Y %I:%M %p",
        "%d %B %Y %I:%M %p",
        "%d/%m/%Y %I:%M %p",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M",
    )
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=_MMT_TZ)
        except ValueError:
            continue
    return None


def _accounts_compatible(expected: str, extracted: dict) -> bool | None:
    """Return True if account matches, False if clearly mismatched, None if OCR found no accounts."""
    exp = re.sub(r"[^a-z0-9]", "", (expected or "").lower())
    if not exp:
        return True
    cands = []
    if extracted.get("to_account"):
        cands.append(extracted["to_account"])
    for c in extracted.get("found_accounts") or []:
        if c not in cands:
            cands.append(c)
    if not cands:
        return None
    for cand in cands:
        nc = re.sub(r"[^a-z0-9]", "", str(cand).lower())
        if not nc:
            continue
        if exp in nc or nc in exp:
            return True
        if "*" in str(cand) and len(nc) >= 4 and exp.endswith(nc[-4:]):
            return True
    return False


def assess_receipt_reliability(
    entered_amount: str,
    extracted: dict,
    expected_account: str = "",
    submitted_dt: datetime | None = None,
    edit_flags: list[str] | None = None,
) -> dict:
    """
    Evaluate receipt reliability for Finance / Admin verification:
      - RELIABLE: readable TX ID, entered amount == SS amount, tx_dt <= SS sent time,
                  matching recipient account, and no editor metadata tampering flags.
      - BLURRY_OR_UNREADABLE: OCR error, blurry capture, or photo shot from another phone
                              where key fields could not be read reliably -> manual watch & approve.
      - CHECK_MISMATCH: readable fields contain one or more discrepancies (e.g. amount mismatch,
                        tx time later than SS sent time, missing TX ID, wrong account, editor flags).
    """
    now_mmt = submitted_dt or datetime.now(_MMT_TZ)
    if now_mmt.tzinfo is None:
        now_mmt = now_mmt.replace(tzinfo=_MMT_TZ)

    is_err = bool(extracted.get("error"))
    ocr_status = str(extracted.get("status", "unknown") or "unknown").strip()
    raw_txt = str(extracted.get("raw_text", "") or "").strip()
    ss_amt_raw = str(extracted.get("amount", "") or "").strip()
    tx_id = str(extracted.get("transaction_id", "") or "").strip()
    dt_str = str(extracted.get("date_time", "") or "").strip()

    ent_digits = re.sub(r"[^0-9]", "", str(entered_amount or ""))
    ss_digits = re.sub(r"[^0-9]", "", ss_amt_raw)

    issues: list[str] = []

    is_blurry = bool(
        is_err
        or (ocr_status not in ("Success", "Failed") and not (ss_digits and tx_id))
        or (not ss_digits and not tx_id)
        or (len(raw_txt) < 12 and not is_err and (not ss_digits or not tx_id))
    )

    amount_ok: bool | None = None
    if ss_digits and ent_digits:
        if int(ent_digits) == int(ss_digits):
            amount_ok = True
        else:
            amount_ok = False
            issues.append(
                f"ပမာဏ မကိုက်ညီပါ (ထည့်ငွေ {int(ent_digits):,} Ks ≠ SS OCR {int(ss_digits):,} Ks)"
            )
    elif not ss_digits:
        issues.append("SS ထဲမှ ငွေပမာဏ ဖတ်မရပါ")

    tx_id_ok = bool(tx_id)
    if not tx_id_ok:
        issues.append("Transaction ID ဖတ်မရ / မတွေ့ရှိပါ")

    tx_dt = parse_mmt_datetime(dt_str)
    time_ok: bool | None = None
    if tx_dt is not None:
        if tx_dt <= now_mmt + timedelta(minutes=2):
            time_ok = True
        else:
            time_ok = False
            issues.append(
                f"ငွေလွှဲချိန် မမှန်ပါ (SS အချိန် {dt_str} သည် ပို့ချိန်ထက် နောက်ကျနေသည်)"
            )
    elif dt_str:
        issues.append(f"ငွေလွှဲချိန် ပုံစံ မမှန် / ဖတ်မရပါ ({dt_str})")
    else:
        issues.append("SS ငွေလွှဲချိန် (Date & Time) ဖတ်မရပါ")

    account_ok = _accounts_compatible(expected_account, extracted)
    if account_ok is False:
        issues.append(
            f"လက်ခံအကောင့် မကိုက်ညီပါ (Expected {expected_account}, Found {extracted.get('to_account') or '-'})"
        )
    elif account_ok is None and expected_account:
        issues.append("လက်ခံအကောင့် နံပါတ် OCR တွင် မပေါ်ပါ")

    extra_flags = [
        str(f) for f in (edit_flags or [])
        if f and not str(f).startswith("Amount mismatch") and not str(f).startswith("Missing TX ID")
    ]
    for fl in extra_flags:
        issues.append(fl)

    if is_blurry:
        status = "BLURRY_OR_UNREADABLE"
        badge = "📸 မှုန်ဝါးနေသော / ဖုန်းတစ်လုံးဖြင့် ရိုက်ထားပုံ (Watch & Approve Manually)"
        admin_guidance = (
            "ပုံမှုန်ဝါးနေခြင်း သို့မဟုတ် အခြားဖုန်းမျက်နှာပြင်ကို ရိုက်ထားခြင်း ဖြစ်နိုင်သဖြင့် "
            "Bot မှ ရှင်းလင်းစွာ မဖတ်နိုင်ပါ။ Admin / Finance မှ ပုံကို တိုက်ရိုက်ကြည့်ရှု၍ "
            "Transaction ID၊ ပမာဏ နှင့် အချိန် မှန်ကန်မှသာ ကိုယ်တိုင် အတည်ပြုပေးပါ။"
        )
        sheet_note = f"📸 မှုန်ဝါး/ဖုန်းရိုက်ပုံ — ကိုယ်တိုင်ကြည့်ရှုစစ်ဆေးပါ ({'; '.join(issues[:2]) or 'OCR unreadable'})"
    elif amount_ok is True and time_ok is True and tx_id_ok and (account_ok is not False) and not extra_flags:
        status = "RELIABLE"
        badge = "🟢 စိတ်ချရသော ပြေစာ (Reliable — ပမာဏနှင့်အချိန် ကိုက်ညီသည်)"
        admin_guidance = (
            "Transaction Amount ကိုက်ညီပြီး ငွေလွှဲချိန်သည် SS ပေးပို့ချိန်ထက် စောသဖြင့် စိတ်ချရသော ပြေစာ ဖြစ်ပါသည်။"
        )
        sheet_note = "🟢 စိတ်ချရသည် (Reliable — Amount & Time ကိုက်ညီ)"
    else:
        status = "CHECK_MISMATCH"
        badge = "🟠 ကွဲလွဲချက် တွေ့ရှိ — ကိုယ်တိုင်စစ်ဆေးပါ (Manual Check)"
        admin_guidance = (
            "အောက်ပါ အချက်အလက်(များ) မကိုက်ညီ / မပြည့်စုံသဖြင့် ကိုယ်တိုင် သေချာစစ်ဆေးပြီးမှ အတည်ပြုပေးပါ -"
        )
        sheet_note = f"🟠 ကိုယ်တိုင်စစ်ပါ: {' | '.join(issues[:3])}"

    return {
        "status": status,
        "is_blurry_or_unreadable": is_blurry,
        "is_reliable": status == "RELIABLE",
        "amount_ok": amount_ok,
        "time_ok": time_ok,
        "tx_id_ok": tx_id_ok,
        "account_ok": account_ok,
        "badge": badge,
        "issues": issues,
        "admin_guidance": admin_guidance,
        "sheet_note": sheet_note,
    }

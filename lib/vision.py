"""
lib/vision.py — Extract payment data from WavePay, KBZPay, and NUGPay screenshots
using OCR.space API and regex parsing.
"""
import re
from datetime import datetime
import requests
from lib import config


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

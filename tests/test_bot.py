"""
tests/test_bot.py — Comprehensive offline test suite for DonatingBot,
PDF Certificate Generation, and the K-12 Bilingual Security & Moderation System.

Run with:
    python -m unittest discover -s tests -v
"""
import base64
import io
import json
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

# Ensure repo root is on sys.path and set dummy test env vars BEFORE importing lib.config
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

_DUMMY_SA = base64.b64encode(json.dumps({
    "type": "service_account",
    "project_id": "test-project",
    "private_key_id": "test-key-id",
    "private_key": "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQCtest\n-----END PRIVATE KEY-----\n",
    "client_email": "test@test-project.iam.gserviceaccount.com",
    "client_id": "1234567890",
    "token_uri": "https://oauth2.googleapis.com/token",
}).encode("utf-8")).decode("ascii")

os.environ["BOT_TOKEN"] = "123456:TEST_TOKEN"
os.environ["ADMIN_IDS"] = "999001,999002"
os.environ["ALLOWED_CHAT_ID"] = "-100111222333"
os.environ["WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["GOOGLE_SPREADSHEET_ID"] = "dummy-sheet-id"
os.environ["GOOGLE_DRIVE_FOLDER_ID"] = "dummy-drive-folder"
os.environ["GOOGLE_SERVICE_ACCOUNT_JSON_BASE64"] = _DUMMY_SA
os.environ["OCR_SPACE_API_KEY"] = "test-ocr-key"
os.environ["GEMINI_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["SIGHTENGINE_API_USER"] = ""
os.environ["SIGHTENGINE_API_SECRET"] = ""
os.environ["RATE_LIMIT_SECONDS"] = "60"
os.environ["MOD_WARN_COOLDOWN_SECONDS"] = "0"
os.environ["MOD_AUTO_MUTE_STRIKES"] = "3"

import telebot
import api.index as app
from lib import cert, messages as MSG, moderation, security, sheets, state, vision


# ─── Test Helpers ─────────────────────────────────────────────────────────────

class FakeWorksheet:
    """In-memory mock of gspread.Worksheet."""

    _next_id = 100

    def __init__(self, title: str, rows: list[list[str]] | None = None, sheet_id: int | None = None):
        FakeWorksheet._next_id += 1
        self.id = sheet_id or FakeWorksheet._next_id
        self.title = title
        self.rows: list[list[str]] = [list(r) for r in (rows or [])]
        self.col_count: int = max((len(r) for r in self.rows), default=13)

    def add_cols(self, n: int):
        self.col_count += n

    def row_values(self, row_idx: int) -> list[str]:
        if 1 <= row_idx <= len(self.rows):
            return list(self.rows[row_idx - 1])
        return []

    def col_values(self, col_idx: int) -> list[str]:
        return [r[col_idx - 1] if len(r) >= col_idx else "" for r in self.rows]

    def get_all_values(self) -> list[list[str]]:
        return [list(r) for r in self.rows]

    def get_all_records(self) -> list[dict]:
        if len(self.rows) <= 1:
            return []
        headers = self.rows[0]
        out = []
        for r in self.rows[1:]:
            rec = {}
            for i, h in enumerate(headers):
                rec[h] = r[i] if i < len(r) else ""
            out.append(rec)
        return out

    def append_row(self, values: list, value_input_option: str = "USER_ENTERED"):
        self.rows.append([str(v) for v in values])

    def update_cell(self, row_idx: int, col_idx: int, val):
        while len(self.rows) < row_idx:
            self.rows.append([])
        row = self.rows[row_idx - 1]
        while len(row) < col_idx:
            row.append("")
        row[col_idx - 1] = str(val)

    def clear(self):
        self.rows.clear()

    def update(self, *args, **kwargs):
        # Support both gspread v5 positional (range_name, values) and gspread v6 (values, range_name) + kwargs
        if "values" in kwargs or "range_name" in kwargs:
            values = kwargs.get("values") if "values" in kwargs else (args[0] if args else [])
            range_name = kwargs.get("range_name") if "range_name" in kwargs else (args[1] if len(args) > 1 else "A1")
        elif len(args) >= 2 and isinstance(args[0], str):
            range_name, values = args[0], args[1]
        elif len(args) >= 2:
            values, range_name = args[0], args[1]
        else:
            values = args[0] if args else []
            range_name = "A1"

        start_cell = str(range_name).split(":")[0]
        row_num = int("".join(c for c in start_cell if c.isdigit()) or "1")
        for offset, row_vals in enumerate(values or []):
            target_idx = row_num - 1 + offset
            while len(self.rows) <= target_idx:
                self.rows.append([])
            self.rows[target_idx] = [str(v) for v in row_vals]


class FakeSpreadsheet:
    def __init__(self, initial: dict[str, list[list[str]]] | None = None):
        self.tabs: dict[str, FakeWorksheet] = {
            k: FakeWorksheet(k, v) for k, v in (initial or {}).items()
        }
        self.batch_calls: list[dict] = []

    def worksheets(self) -> list[FakeWorksheet]:
        return list(self.tabs.values())

    def fetch_sheet_metadata(self) -> dict:
        return {"sheets": [{"properties": {"sheetId": ws.id, "title": ws.title}, "charts": []} for ws in self.tabs.values()]}

    def batch_update(self, body: dict):
        self.batch_calls.append(body)

    def del_worksheet(self, ws: FakeWorksheet):
        self.tabs.pop(ws.title, None)

    def worksheet(self, name: str) -> FakeWorksheet:
        if name not in self.tabs:
            import gspread
            raise gspread.WorksheetNotFound(name)
        return self.tabs[name]

    def add_worksheet(self, title: str, rows: int = 1000, cols: int = 10) -> FakeWorksheet:
        ws = FakeWorksheet(title)
        self.tabs[title] = ws
        return ws


def _make_user(uid: int = 1001, first_name: str = "Hnin", last_name: str = "Wai", username: str = "hninwai"):
    u = MagicMock(spec=telebot.types.User)
    u.id = uid
    u.first_name = first_name
    u.last_name = last_name
    u.username = username
    return u


def _make_chat(cid: int = -100555666, ctype: str = "supergroup", title: str = "Grade 9 Class"):
    c = MagicMock(spec=telebot.types.Chat)
    c.id = cid
    c.type = ctype
    c.title = title
    c.linked_chat_id = None
    return c


def _make_message(
    text: str | None = None,
    caption: str | None = None,
    chat_type: str = "supergroup",
    chat_id: int = -100555666,
    user_id: int = 1001,
    username: str = "student1",
    first_name: str = "Student",
    message_id: int = 42,
    entities: list | None = None,
    caption_entities: list | None = None,
    photo: list | None = None,
    document=None,
    sticker=None,
    reply_markup=None,
    sender_chat=None,
    has_media_spoiler: bool = False,
    poll=None,
):
    m = MagicMock(spec=telebot.types.Message)
    m.message_id = message_id
    m.chat = _make_chat(chat_id, chat_type, "School Group" if chat_type != "private" else "")
    m.from_user = _make_user(user_id, first_name, "", username) if user_id is not None else None
    m.sender_chat = sender_chat
    m.text = text
    m.caption = caption
    m.entities = entities or []
    m.caption_entities = caption_entities or []
    m.photo = photo
    m.video = None
    m.animation = None
    m.video_note = None
    m.sticker = sticker
    m.document = document
    m.reply_markup = reply_markup
    m.link_preview_options = None
    m.quote = None
    m.poll = poll
    m.reply_to_message = None
    m.has_media_spoiler = has_media_spoiler
    if photo:
        m.content_type = "photo"
    elif document:
        m.content_type = "document"
    elif sticker:
        m.content_type = "sticker"
    elif poll:
        m.content_type = "poll"
    else:
        m.content_type = "text"
    return m


def _make_entity(etype: str, offset: int = 0, length: int = 0, url: str | None = None):
    e = MagicMock()
    e.type = etype
    e.offset = offset
    e.length = length
    e.url = url
    return e


def _make_skin_image_bytes(skin: bool = True) -> bytes:
    """Create a synthetic image: skin-exposure image OR white document receipt image."""
    im = Image.new("RGB", (200, 200), (255, 255, 255))
    d = ImageDraw.Draw(im)
    if skin:
        # Fill canvas with varied human skin-tone shading (YCbCr skin range + texture variance)
        for y in range(200):
            for x in range(200):
                delta = ((x * 7 + y * 5) % 30) - 15
                im.putpixel((x, y), (min(255, 215 + delta), max(0, 155 + delta), max(0, 125 + delta)))
    else:
        # White receipt with dark text bars
        for y in range(20, 180, 25):
            d.rectangle([20, y, 180, y + 6], fill=(30, 30, 30))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return buf.getvalue()


# ─── 1. Certificate Generation Tests ──────────────────────────────────────────

class TestCertificateGeneration(unittest.TestCase):

    def test_certificate_pdf_valid_and_compact(self):
        pdf = cert.generate_certificate_pdf("Ma Hnin Wai", "50000", "2026-08-12 01:19:00 PM MMT")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreater(len(pdf), 100_000)
        self.assertLess(len(pdf), 5_000_000)

    def test_certificate_pixel_placement_no_overlap(self):
        """
        Verify rendered text lands in the intended zones of 25.png:
        - Amount '50,000' must NOT touch 'THIS CERTIFICATE IS PRESENTED TO :' (y=1694..1766)
        - Amount '50,000' MUST appear inside the blank gap x=[1965..2486], y=[2560..2675]
        - Amount must NOT overlap 'MMK' at x=[2492..2760]
        """
        template = Image.open(cert._TEMPLATE).convert("RGB")
        rendered = cert.render_certificate_image("Ma Hnin Wai", "50000", "2026-08-12")
        self.assertEqual(rendered.size, (6250, 4419))

        tp = template.load()
        rp = rendered.load()

        # Check 1: Nothing changed in y=[1680..1770] (THIS CERTIFICATE IS PRESENTED TO :)
        for y in range(1685, 1770, 5):
            for x in range(2000, 4200, 10):
                self.assertEqual(tp[x, y], rp[x, y], f"Unexpected drawing over header text at ({x},{y})")

        # Check 2: Name drawn inside white name zone y=[1900..2450]
        name_diff = 0
        for y in range(1950, 2400, 8):
            for x in range(1800, 4400, 8):
                if tp[x, y] != rp[x, y]:
                    name_diff += 1
        self.assertGreater(name_diff, 200, "Recipient name was not rendered in white name zone")

        # Check 3: Amount drawn inside gap x=[1965..2486], y=[2565..2675]
        amt_diff = 0
        for y in range(2565, 2675, 2):
            for x in range(1965, 2486, 2):
                if tp[x, y] != rp[x, y]:
                    amt_diff += 1
        self.assertGreater(amt_diff, 150, "Amount was not rendered inside body gap")

        # Check 4: Nothing overwritten onto 'MMK' (x=[2495..2760], y=[2565..2675])
        for y in range(2565, 2675, 3):
            for x in range(2495, 2760, 3):
                self.assertEqual(tp[x, y], rp[x, y], f"Amount overlapped MMK at ({x},{y})")

        # Check 5: Date drawn at bottom y=[3900..4050]
        date_diff = 0
        for y in range(3900, 4050, 4):
            for x in range(2200, 4100, 4):
                if tp[x, y] != rp[x, y]:
                    date_diff += 1
        self.assertGreater(date_diff, 100, "Date was not rendered at bottom center")

    def test_certificate_large_amount_long_name_and_emoji_fallback(self):
        # Huge amount auto-shrinks and stays inside gap
        rendered = cert.render_certificate_image(
            "U Kyaw Swar Min Htet Naing Oo", "10000000", "2026-08-01"
        )
        self.assertEqual(rendered.size, (6250, 4419))

        # Emoji-only name safely falls back to Student ID instead of empty/tofu
        font_path, safe_text = cert._select_name_font_and_text("🌸🎓✨", fallback_name="G9A001")
        self.assertEqual(safe_text, "G9A001")

        # Mixed emoji + Latin keeps Latin cleanly
        _, mixed_text = cert._select_name_font_and_text("🌸 Ma Hnin Wai 🎓", fallback_name="G9A001")
        self.assertEqual(mixed_text, "Ma Hnin Wai")

    def test_certificate_date_formats(self):
        self.assertEqual(cert._format_date("2026-08-01 01:00:00 PM MMT"), "1st  August, 2026")
        self.assertEqual(cert._format_date("2026-08-02"), "2nd  August, 2026")
        self.assertEqual(cert._format_date("2026-08-03"), "3rd  August, 2026")
        self.assertEqual(cert._format_date("2026-08-11"), "11th  August, 2026")
        self.assertEqual(cert._format_date("21/08/2026"), "21st  August, 2026")


# ─── 2. OCR / Receipt Parsing Tests ───────────────────────────────────────────

class TestVisionParsing(unittest.TestCase):

    def test_wavepay_dual_account_selects_receiver(self):
        raw = """
        WavePay
        Transaction Successful
        From: 09111222333
        To: 09941197735
        Amount 50,000.00 Ks
        Fee 0.00 Ks
        Transaction ID: 998877665544
        30 July 2026 12:19 PM
        """
        res = vision.parse_payment_text(raw)
        self.assertEqual(res["payment_type"], "WavePay")
        self.assertEqual(res["status"], "Success")
        self.assertEqual(res["amount"], "50000")
        self.assertEqual(res["to_account"], "09941197735")
        self.assertEqual(res["from_account"], "09111222333")
        self.assertEqual(res["transaction_id"], "998877665544")
        self.assertIn("2026-07-30", res["date_time"])

    def test_nugpay_id_and_tx_exclusion_of_phone(self):
        raw = """
        NUGPay
        Transfer Complete
        Receiver: sayarkhant*nugpay.app
        Phone: 09981059064
        Amount: 25,000 MMK
        Ref No: NUGTX2026081201
        12/08/2026 14:30
        """
        res = vision.parse_payment_text(raw)
        self.assertEqual(res["payment_type"], "NUGPay")
        self.assertEqual(res["status"], "Success")
        self.assertEqual(res["amount"], "25000")
        self.assertEqual(res["to_account"], "sayarkhant*nugpay.app")
        self.assertEqual(res["transaction_id"], "NUGTX2026081201")

    def test_failed_status_detection(self):
        raw = "KBZPay\nTransaction Failed\nAmount: 10,000 Ks"
        res = vision.parse_payment_text(raw)
        self.assertEqual(res["payment_type"], "KBZPay")
        self.assertEqual(res["status"], "Failed")


# ─── 3. Google Sheets Schema & Stats Tests ────────────────────────────────────

class TestSheetsIntegration(unittest.TestCase):

    def setUp(self):
        sheets.clear_caches()
        self.fake_ss = FakeSpreadsheet({
            "Donations": [
                sheets._DONATIONS_HEADERS[:13],  # Simulate existing 13-col live sheet!
                [
                    "2026-08-12 01:00:00 PM MMT", "G9A001", "Grade 9", "KBZ",
                    "50000", "50000", "2026-08-12 12:55:00 PM MMT",
                    "09111111111", "09981059064", "TX111222333",
                    "https://drive.google.com/file/d/abc/view", "hninwai", "1001",
                ],
            ],
            "Payment Accounts": [
                sheets._ACCOUNTS_HEADERS,
                ["Grade 9", "Daw Aye Aye", "09981059064", "Ko Khant", "09941197735", "Sayar Khant", "sayarkhant*nugpay.app", "TRUE"],
            ],
            "Settings": [
                ["Key", "Value"],
                ["welcome_message", "Welcome Test"],
            ],
            "Users": [
                ["User ID", "Username", "First Seen"],
            ],
        })
        self.patcher = patch("lib.sheets._get_spreadsheet", return_value=self.fake_ss)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        sheets.clear_caches()

    def test_append_donation_upgrades_header_and_aligns_columns(self):
        ok = sheets.append_donation(
            student_id="G9A002", class_name="Grade 9", method="Wave",
            entered_amount="30000", ss_amount="30000",
            date_time="2026-08-12 02:00:00 PM MMT",
            from_account="09222222222", to_account="09941197735",
            transaction_id="TX999888777", screenshot_link="https://drive/xyz",
            submitted_by="mgmg", user_id=2002,
        )
        self.assertTrue(ok)
        ws = self.fake_ss.worksheet("Donations")
        self.assertEqual(len(ws.rows[0]), 18)
        self.assertEqual(ws.rows[0][13], "Amount Match")
        self.assertEqual(ws.rows[0][14], "Status")
        self.assertEqual(ws.rows[2][9], "TX999888777")
        self.assertEqual(ws.rows[2][12], "2002")
        self.assertEqual(ws.rows[2][14], "Pending")

        # Duplicate check: same tx + same student -> True; same tx + different student -> False
        self.assertTrue(sheets.is_duplicate_transaction("TX111222333", "G9A001"))
        self.assertFalse(sheets.is_duplicate_transaction("TX111222333", "G9A999"))
        self.assertTrue(sheets.is_duplicate_transaction("TX999888777", "G9A002"))

        # Certificate confirmed lookup allows legacy row (1001), blocks unconfirmed Pending row (2002)
        d1 = sheets.get_latest_confirmed_donation_by_user(1001)
        self.assertIsNotNone(d1)
        self.assertEqual(d1["Student ID"], "G9A001")
        self.assertIsNone(sheets.get_latest_confirmed_donation_by_user(2002))
        d2_any = sheets.get_latest_donation_by_user(2002)
        self.assertIsNotNone(d2_any)
        self.assertEqual(d2_any["Status"], "Pending")

    def test_admins_tab_and_monthly_sheet_automation_totals(self):
        from datetime import datetime
        sheets.setup_sheets()

        # Admins sheet seeded with env ADMIN_IDS & allows adding dynamic sheet admins
        admins = sheets.get_admins()
        admin_ids_in_sheet = {int(a["Admin User ID"]) for a in admins}
        self.assertEqual(admin_ids_in_sheet, {999001, 999002})

        sheets.register_or_update_admin(888123, full_name="Sayar Thu", username="sayarthu", role="Finance Admin")
        self.assertTrue(security.is_admin(888123))

        # Add KBZ (Pending -> Confirmed), Wave (Confirmed), NUG (Confirmed via edit), Wave (Rejected) in 2026-12
        dec_ts = "2026-12-15 10:00:00 AM MMT"
        sheets.append_donation("G9A010", "Grade 9", "KBZ", "50000", "50000", dec_ts, "091", "0998", "TXD1", "https://d/1", "stu1", 3001, submitted_at=dec_ts)
        sheets.append_donation("G9A011", "Grade 9", "Wave", "30000", "30000", dec_ts, "092", "0994", "TXD2", "https://d/2", "stu2", 3002, submitted_at=dec_ts)
        sheets.append_donation("G9A012", "Grade 9", "NUG", "20000", "25000", dec_ts, "093", "nug1", "TXD3", "https://d/3", "stu3", 3003, submitted_at=dec_ts)
        sheets.append_donation("G9A013", "Grade 9", "Wave", "99000", "99000", dec_ts, "094", "0994", "TXD4", "https://d/4", "stu4", 3004, submitted_at=dec_ts)

        pending = sheets.get_pending_donations()
        self.assertEqual(len(pending), 4)

        sheets.confirm_donation(pending[0]["row_num"], "Sayar Khant")
        sheets.confirm_donation(pending[1]["row_num"], "Sayar Khant")
        sheets.confirm_donation(pending[2]["row_num"], "Sayar Khant", confirmed_amount="25000")
        sheets.reject_donation(pending[3]["row_num"], "Sayar Khant")

        # Rejected TX allows student retry
        self.assertFalse(sheets.is_duplicate_transaction("TXD4", "G9A013"))

        # Check monthly sheet "2026 December" structure: KPI formulas, Per-Account Breakdown (KBZ/Wave/NUG), and transactions
        ws_dec = self.fake_ss.worksheet("2026 December")
        formulas_col_b = [r[1] for r in ws_dec.rows[2:8]]
        self.assertTrue(any('=SUMIFS(P' in f and 'O:O' not in f and '"Confirmed")' in f for f in formulas_col_b))
        self.assertTrue(any('"KBZ*"' in f for f in formulas_col_b))
        self.assertTrue(any('"Wave*"' in f for f in formulas_col_b))
        self.assertTrue(any('"NUG*"' in f for f in formulas_col_b))

        # Isolated Per-Account Breakdown section with Brand tile col A, Provider Subtotals, and Final Audit Totals
        self.assertIn("Receiving Account Breakdown", ws_dec.rows[9][0])
        self.assertEqual(
            ws_dec.rows[10][:5],
            ["Brand", "Payment Method", "Account Holder Name", "Account Number / ID", "Confirmed Total (Ks)"],
        )
        acct_section_methods = [r[1] for r in ws_dec.rows[11:] if len(r) > 1 and r[1] in ("KBZPay", "WavePay", "NUGPay")]
        self.assertIn("KBZPay", acct_section_methods)
        self.assertIn("WavePay", acct_section_methods)
        self.assertIn("NUGPay", acct_section_methods)
        col_b_all = [r[1] for r in ws_dec.rows if len(r) > 1]
        self.assertTrue(any("KBZPay Subtotal" in b for b in col_b_all), col_b_all)
        self.assertTrue(any("WavePay Subtotal" in b for b in col_b_all), col_b_all)
        self.assertTrue(any("NUGPay Subtotal" in b for b in col_b_all), col_b_all)
        self.assertTrue(any("All KBZPay Accounts Sum" in b for b in col_b_all), col_b_all)
        self.assertTrue(any("FINAL GRAND TOTAL" in b for b in col_b_all), col_b_all)
        tx_hdr_idx = next(i for i, r in enumerate(ws_dec.rows) if r and r[0] == "Submitted At")
        self.assertEqual(ws_dec.rows[tx_hdr_idx][:4], ["Submitted At", "Student ID", "Class", "Payment Method"])
        self.assertEqual(len(ws_dec.rows) - (tx_hdr_idx + 1), 4)  # 4 Dec donations below transaction header

        m_stats = sheets.get_monthly_stats(2026, 12)
        self.assertEqual(m_stats["total_count"], 3)
        self.assertEqual(m_stats["total_entered_ks"], 105000)  # 50k + 30k + 25k (excludes Rejected 99k!)
        self.assertEqual(m_stats["by_method"]["KBZ"], 50000)
        self.assertEqual(m_stats["by_method"]["Wave"], 30000)
        self.assertEqual(m_stats["by_method"]["NUG"], 25000)
        by_acc = {(a["method"], a["account_number"]): a["confirmed_ks"] for a in m_stats["by_account"]}
        self.assertEqual(by_acc[("KBZ", "09981059064")], 50000)
        self.assertEqual(by_acc[("Wave", "09941197735")], 30000)
        self.assertEqual(by_acc[("NUG", "nug1")], 25000)

        # Telegram monthly stats text displays per-account breakdown cleanly
        with patch("lib.sheets._mmt_now", return_value=datetime(2026, 12, 21, 12, 0, tzinfo=sheets._MMT_TZ)):
            stats_txt = app._build_stats_text()
        self.assertIn("အကောင့်အလိုက် လက်ခံရရှိငွေ", stats_txt)
        self.assertIn("09981059064", stats_txt)
        self.assertIn("09941197735", stats_txt)

        # Simulate month rollover to January 2027 -> automatic tab creation!
        jan_2027 = datetime(2027, 1, 1, 0, 5, tzinfo=sheets._MMT_TZ)
        with patch("lib.sheets._mmt_now", return_value=jan_2027):
            synced = sheets.sync_all_monthly_sheets()
        self.assertIn("2027 January", self.fake_ss.tabs)
        self.assertTrue(any(item["tab_title"] == "2027 January" and item["created"] for item in synced))

    def test_stats_separate_kbz_wave_nug(self):
        sheets.append_donation(
            student_id="G9A002", class_name="Grade 9", method="Wave",
            entered_amount="30000", ss_amount="30000",
            date_time="", from_account="", to_account="",
            transaction_id="TX2", screenshot_link="", submitted_by="u2", user_id=2002,
        )
        monthly = sheets.get_monthly_stats(2026, 8)
        self.assertEqual(monthly["by_method"]["KBZ"], 50000)
        # Note: row 2 was appended with today's MMT timestamp, so August row 1 has KBZ 50,000
        daily_aug12 = sheets.get_daily_stats("2026-08-12")
        self.assertEqual(daily_aug12["total_count"], 1)
        self.assertEqual(daily_aug12["by_method"]["KBZ"], 50000)
        self.assertEqual(daily_aug12["by_method"]["Wave"], 0)

    def test_custom_banned_words_and_mod_settings(self):
        ok, words = sheets.add_custom_banned_word("BadCustomPhrase")
        self.assertTrue(ok)
        self.assertIn("badcustomphrase", words)
        ok_rm, words_after = sheets.remove_custom_banned_word("badcustomphrase")
        self.assertTrue(ok_rm)
        self.assertEqual(words_after, [])

        sheets.update_chat_mod_settings("GLOBAL", media_lock=True)
        cfg = sheets.get_chat_mod_settings(-100999)
        self.assertTrue(cfg["media_lock"])
        sheets.update_chat_mod_settings(-100999, media_lock=False)
        self.assertFalse(sheets.get_chat_mod_settings(-100999)["media_lock"])

    def test_monitored_chat_categories_and_removal(self):
        sheets.register_monitored_chat(-100101, "Grade 3 Group", "supergroup", "active")
        sheets.register_monitored_chat(-100102, "Teachers Room", "group", "active")
        self.assertTrue(sheets.set_chat_category(-100101, "Primary"))
        self.assertTrue(sheets.set_chat_category(-100102, "Teachers"))

        self.assertEqual(sheets.get_chat_ids_by_category("Primary"), [-100101])
        self.assertEqual(sheets.get_chat_ids_by_category("Teachers"), [-100102])
        self.assertEqual(set(sheets.get_chat_ids_by_category("ALL_CHATS")), {-100101, -100102})

        self.assertTrue(sheets.remove_monitored_chat(-100101))
        self.assertEqual(sheets.get_chat_ids_by_category("Primary"), [])
        self.assertEqual(sheets.get_chat_ids_by_category("ALL_CHATS"), [-100102])


# ─── 4. K-12 Bilingual Moderation & Link Protection Tests ─────────────────────

class TestK12Moderation(unittest.TestCase):

    def setUp(self):
        state._strikes.clear()
        moderation._warn_cooldowns.clear()
        security.clear_security_caches()
        sheets.clear_caches()

        self.fake_ss = FakeSpreadsheet({
            "Settings": [["Key", "Value"]],
        })
        self.ss_patcher = patch("lib.sheets._get_spreadsheet", return_value=self.fake_ss)
        self.ss_patcher.start()

        self.bot = MagicMock(spec=telebot.TeleBot)
        me = MagicMock()
        me.id = 888888
        self.bot.get_me.return_value = me

    def tearDown(self):
        self.ss_patcher.stop()
        sheets.clear_caches()

    def _member_status(self, status: str):
        m = MagicMock()
        m.status = status
        return m

    def test_links_blocked_for_non_admins_all_vectors(self):
        self.bot.get_chat_member.return_value = self._member_status("member")

        link_messages = [
            _make_message(text="Check this https://example.com/promo"),
            _make_message(text="Join t.me/secretgroup now"),
            _make_message(text="Visit www.badsite.xyz"),
            _make_message(text="Click example.com/login"),
            _make_message(text="Go to badsite [dot] com"),
            _make_message(text="Click here", entities=[_make_entity("text_link", 0, 10, "https://phish.org")]),
            _make_message(text="h t t p s : / / evil.org/123"),
            _make_message(caption="Look at this photo", photo=[MagicMock(file_id="p1", file_size=500)],
                          caption_entities=[_make_entity("url", 0, 0)], text=None),
            _make_message(caption="bit.ly/3xyz", photo=[MagicMock(file_id="p1", file_size=500)], text=None),
        ]

        # Also inline keyboard URL button
        btn = MagicMock()
        btn.url = "https://spam.com"
        btn.login_url = None
        btn.web_app = None
        rm = MagicMock()
        rm.inline_keyboard = [[btn]]
        link_messages.append(_make_message(text="Free prize", reply_markup=rm))

        for idx, msg in enumerate(link_messages):
            res = moderation.evaluate_message(self.bot, msg)
            self.assertTrue(res["violating"], f"Link vector #{idx} was not blocked!")
            self.assertEqual(res["category"], "link", f"Link vector #{idx} wrong category: {res}")

    def test_links_allowed_for_admins_and_channels_but_not_spoofed_channels(self):
        # Group admin allowed to send links
        self.bot.get_chat_member.return_value = self._member_status("administrator")
        admin_msg = _make_message(text="Homework link: https://classroom.google.com", user_id=5001)
        res = moderation.evaluate_message(self.bot, admin_msg)
        self.assertFalse(res["violating"])

        # Anonymous admin (sender_chat.id == chat.id) allowed
        anon_chat = _make_chat(-100555666, "supergroup")
        anon_msg = _make_message(text="https://school.edu.mm", chat_id=-100555666, user_id=1087968824, sender_chat=anon_chat)
        self.assertFalse(moderation.evaluate_message(self.bot, anon_msg)["violating"])

        # Channel post allowed to contain links
        chan_msg = _make_message(text="Official notice: https://school.edu.mm", chat_type="channel", chat_id=-100777888)
        self.assertFalse(moderation.evaluate_message(self.bot, chan_msg)["violating"])

        # Spoofed external channel posting via Channel_Bot (sender_chat.id != chat.id) MUST be blocked!
        ext_sender = _make_chat(-100999888, "channel", "Spam Channel")
        spoof_msg = _make_message(text="Join https://t.me/spamchan", chat_id=-100555666, user_id=136817688, sender_chat=ext_sender)
        res_spoof = moderation.evaluate_message(self.bot, spoof_msg)
        self.assertTrue(res_spoof["violating"])
        self.assertEqual(res_spoof["category"], "link")

    def test_bilingual_harassment_and_nsfw_text_detection(self):
        # English profanity, threats, leetspeak, wildcard, spaced, Cyrillic homoglyphs
        en_bad = [
            "you are a fucking idiot",
            "send nudes right now",
            "go kill yourself loser",
            "check out p0rn and s3x",
            "f**k you b**ch",
            "f u c k off",
            "watch рorn here",  # Cyrillic 'р'
            "you b!tch",
        ]
        for s in en_bad:
            hit, cat, _ = moderation.detect_violating_text(s, use_cloud_ai=False)
            self.assertTrue(hit, f"Failed to flag English violation: {s!r}")

        # Burmese Unicode NSFW & harassment
        mm_bad = [
            "မင်းက စောက်ရူးပဲ",
            "လီးပဲကွာ",
            "ဖာသည်မ",
            "ကိုယ်တုံးလုံးပုံ ပို့ပေး",
            "အပြာကား ကြည့်မယ်",
            "မင်းသေလိုက်တော့",
            "ခွေးမသား",
        ]
        for s in mm_bad:
            hit, cat, _ = moderation.detect_violating_text(s, use_cloud_ai=False)
            self.assertTrue(hit, f"Failed to flag Burmese violation: {s!r}")

        # Zawgyi-encoded Burmese slurs (pre-base \u1031 + \u1039 killer + \u103b ya-yit)
        zg_bad = [
            "\u1031\u1005\u102c\u1000\u1039\u1015\u1010\u1039",  # ေစာက္ပတ္ -> စောက်ပတ်
            "\u1021\u103b\u1015\u102c\u1000\u102c\u1038",      # အျပာကား -> အပြာကား
            "\u1031\u1001\u103c\u1038\u101e\u102c\u1038",      # ေခြးသား -> ခွေးသား
        ]
        for s in zg_bad:
            hit, cat, _ = moderation.detect_violating_text(s, use_cloud_ai=False)
            self.assertTrue(hit, f"Failed to flag Zawgyi violation: {s!r}")

        # Romanized Burmese (Burglish)
        burglish_bad = [
            "ma aye loe",
            "sauk pat kaung",
            "khway ma thar",
            "a pyar kar",
        ]
        for s in burglish_bad:
            hit, cat, _ = moderation.detect_violating_text(s, use_cloud_ai=False)
            self.assertTrue(hit, f"Failed to flag Burglish violation: {s!r}")

    def test_no_false_positives_on_clean_k12_school_messages(self):
        clean_texts = [
            "Good morning teacher! I finished the class assignment and assessment.",
            "Please pass the document to Mr. Lee before 5.000 pm.",
            "Water is 1.5 liters, check v2.1 notes.",
            "The therapist helped with study stress.",
            "မင်္ဂလာပါ ဆရာမ၊ ကျောင်းသားများ စာမေးပွဲ ဖြေဆိုပါ။",
            "နွားနို့သောက်ပါ ကျန်းမာရေးအတွက် ကောင်းပါတယ်။",
            "လိင်ခွဲခြားမှုမရှိဘဲ ပညာသင်ကြားခွင့် ရှိပါသည်။",
            "ချောက်ကမ်းပါး ရေစောက်နက်ပါသည်။",
            "50,000 Ks donated for Grade 9",
        ]
        for s in clean_texts:
            has_link, link_det = moderation.detect_links_in_text(s)
            self.assertFalse(has_link, f"False-positive link on clean text {s!r}: {link_det}")
            hit, cat, reason = moderation.detect_violating_text(s, use_cloud_ai=False)
            self.assertFalse(hit, f"False-positive text violation on {s!r}: {cat} {reason}")

    def test_nude_proof_media_detection_and_document_guard(self):
        # Skin exposure image flagged
        skin_bytes = _make_skin_image_bytes(skin=True)
        res_skin = moderation.analyze_image_nudity_heuristic(skin_bytes)
        self.assertTrue(res_skin["is_nsfw_suspect"], f"Expected skin suspect, got {res_skin}")

        # White receipt / homework document NOT flagged
        doc_bytes = _make_skin_image_bytes(skin=False)
        res_doc = moderation.analyze_image_nudity_heuristic(doc_bytes)
        self.assertFalse(res_doc["is_nsfw_suspect"], f"Receipt false-positived: {res_doc}")
        self.assertTrue(res_doc["is_document_like"])

        # Unsafe document filename & sticker pack blocked
        self.bot.get_chat_member.return_value = self._member_status("member")
        bad_doc = MagicMock()
        bad_doc.file_name = "secret_nude_photo.jpg"
        bad_doc.mime_type = "image/jpeg"
        bad_doc.file_size = 1000
        bad_doc.thumbnail = None
        msg_doc = _make_message(document=bad_doc)
        res = moderation.evaluate_message(self.bot, msg_doc)
        self.assertTrue(res["violating"])
        self.assertEqual(res["category"], "nsfw_media")

        bad_sticker = MagicMock()
        bad_sticker.set_name = "hentai_18_pack"
        bad_sticker.file_id = "st1"
        bad_sticker.is_animated = False
        bad_sticker.is_video = False
        msg_st = _make_message(sticker=bad_sticker)
        res_st = moderation.evaluate_message(self.bot, msg_st)
        self.assertTrue(res_st["violating"])
        self.assertEqual(res_st["category"], "nsfw_media")

        # Spoilered media from non-admin blocked
        spoiler_msg = _make_message(photo=[MagicMock(file_id="p1", file_size=500)], has_media_spoiler=True)
        res_sp = moderation.evaluate_message(self.bot, spoiler_msg)
        self.assertTrue(res_sp["violating"])
        self.assertEqual(res_sp["category"], "nsfw_media")

    def test_enforcement_deletes_strikes_and_auto_mutes(self):
        self.bot.get_chat_member.return_value = self._member_status("member")
        for i in range(1, 4):
            msg = _make_message(text="visit https://spam.com", user_id=3003, message_id=100 + i)
            ev = moderation.evaluate_message(self.bot, msg)
            self.assertTrue(ev["violating"])
            moderation.enforce_moderation(self.bot, msg, ev)

        self.assertEqual(self.bot.delete_message.call_count, 3)
        # 3rd strike triggers restrict_chat_member mute
        self.assertEqual(self.bot.restrict_chat_member.call_count, 1)
        logs = sheets.get_recent_mod_logs(10)
        self.assertEqual(len(logs), 3)


# ─── 5. End-to-End Bot Flows & Webhook Tests ──────────────────────────────────

class TestEndToEndBotFlows(unittest.TestCase):

    def setUp(self):
        state._states.clear()
        state._rate_limits.clear()
        state._strikes.clear()
        moderation._warn_cooldowns.clear()
        security.clear_security_caches()
        sheets.clear_caches()

        self.fake_ss = FakeSpreadsheet({
            "Donations": [sheets._DONATIONS_HEADERS],
            "Payment Accounts": [
                sheets._ACCOUNTS_HEADERS,
                ["Grade 9", "Daw Aye Aye", "09981059064", "Ko Khant", "09941197735", "Sayar Khant", "sayarkhant*nugpay.app", "TRUE"],
            ],
            "Settings": [
                ["Key", "Value"],
                ["welcome_message", "Welcome to School Bot"],
                ["thank_you_message", "Thanks {student_id} {class_name} {method} {amount} {account_name} {transaction_id} {date_time}"],
            ],
            "Users": [["User ID", "Username", "First Seen"]],
        })
        self.ss_patcher = patch("lib.sheets._get_spreadsheet", return_value=self.fake_ss)
        self.ss_patcher.start()

        self.orig_send = app.bot.send_message
        self.orig_photo = app.bot.send_photo
        self.orig_doc = app.bot.send_document
        self.orig_del = app.bot.delete_message
        self.orig_ans = app.bot.answer_callback_query
        self.orig_gcm = app.bot.get_chat_member
        self.orig_me = app.bot.get_me
        self.orig_gf = app.bot.get_file
        self.orig_dl = app.bot.download_file
        self.orig_edit = app.bot.edit_message_text
        self.orig_restrict = app.bot.restrict_chat_member
        self.orig_get_chat = app.bot.get_chat
        self.orig_copy = app.bot.copy_message
        self.orig_set_cmds = getattr(app.bot, "set_my_commands", None)

        app.bot.send_message = MagicMock(return_value=MagicMock(message_id=777))
        app.bot.send_photo = MagicMock(return_value=MagicMock(message_id=778, photo=[MagicMock(file_id="cached_fid_1")]))
        app.bot.send_document = MagicMock()
        app.bot.delete_message = MagicMock()
        app.bot.answer_callback_query = MagicMock()
        app.bot.edit_message_text = MagicMock()
        app.bot.restrict_chat_member = MagicMock()
        app.bot.copy_message = MagicMock()
        app.bot.set_my_commands = MagicMock(return_value=True)
        app._PHOTO_FILE_ID_CACHE.clear()
        app.bot.get_chat = MagicMock(return_value=_make_chat(-100888999, "supergroup", "G10 Homework"))
        app.bot.get_me = MagicMock(return_value=MagicMock(id=888888, username="khantsschoolassistantbot"))
        member_ok = MagicMock()
        member_ok.status = "member"
        app.bot.get_chat_member = MagicMock(return_value=member_ok)
        app.bot.get_file = MagicMock(return_value=MagicMock(file_path="photos/receipt.jpg"))
        app.bot.download_file = MagicMock(return_value=b"fake-jpg-bytes")

    def tearDown(self):
        app.bot.send_message = self.orig_send
        app.bot.send_photo = self.orig_photo
        app.bot.send_document = self.orig_doc
        app.bot.delete_message = self.orig_del
        app.bot.answer_callback_query = self.orig_ans
        app.bot.get_chat_member = self.orig_gcm
        app.bot.get_me = self.orig_me
        app.bot.get_file = self.orig_gf
        app.bot.download_file = self.orig_dl
        app.bot.edit_message_text = self.orig_edit
        app.bot.restrict_chat_member = self.orig_restrict
        app.bot.get_chat = self.orig_get_chat
        app.bot.copy_message = self.orig_copy
        if self.orig_set_cmds is not None:
            app.bot.set_my_commands = self.orig_set_cmds
        app._PHOTO_FILE_ID_CACHE.clear()
        self.ss_patcher.stop()
        sheets.clear_caches()

    def test_group_chatter_silent_and_violation_deleted(self):
        # Clean group message must NOT elicit DM /start prompt!
        clean_grp = _make_message(text="မင်္ဂလာပါ ဆရာ", chat_type="supergroup", chat_id=-100555666, user_id=4001)
        app.handle_group_message(clean_grp)
        app.bot.send_message.assert_not_called()
        app.bot.delete_message.assert_not_called()

        # Violating link in group MUST be deleted
        bad_grp = _make_message(text="https://spam.link", chat_type="supergroup", chat_id=-100555666, user_id=4001, message_id=55)
        app.handle_group_message(bad_grp)
        app.bot.delete_message.assert_called_once_with(-100555666, 55)

    def test_full_donation_flow_and_certificate_generation(self):
        uid = 5005
        # 1. /start
        start_msg = _make_message(text="/start", chat_type="private", chat_id=uid, user_id=uid, first_name="Ma Hnin", username="mahnin")
        app.cmd_start(start_msg)
        self.assertIn("Welcome to School Bot", app.bot.send_message.call_args[0][1])

        # 2. Tap begin
        call_begin = MagicMock()
        call_begin.id = "cb1"
        call_begin.from_user = _make_user(uid, "Ma Hnin", "Wai", "mahnin")
        call_begin.message = MagicMock(chat=MagicMock(id=uid, type="private"), message_id=10)
        call_begin.data = "begin"
        app.handle_callback(call_begin)
        self.assertEqual(state.get_step(uid), "waiting_student_id")

        # 3. Student ID
        app.handle_text(_make_message(text="g9a-001", chat_type="private", chat_id=uid, user_id=uid))
        self.assertEqual(state.get_step(uid), "waiting_class")

        # 4. Select Class & Method (KBZ)
        call_cls = MagicMock(id="cb2", from_user=call_begin.from_user, message=call_begin.message, data="class:Grade 9")
        app.handle_callback(call_cls)
        call_met = MagicMock(id="cb3", from_user=call_begin.from_user, message=call_begin.message, data="method:KBZ")
        app.handle_callback(call_met)
        app.bot.send_photo.assert_called()
        self.assertIn("09981059064", app.bot.send_photo.call_args[1]["caption"])
        self.assertEqual(state.get_step(uid), "waiting_amount")

        # 5. Amount
        app.handle_text(_make_message(text="50,000", chat_type="private", chat_id=uid, user_id=uid))
        self.assertEqual(state.get_step(uid), "waiting_screenshot")

        # 6. Screenshot photo
        photo_msg = _make_message(
            chat_type="private", chat_id=uid, user_id=uid,
            first_name="Ma Hnin", username="mahnin",
            photo=[MagicMock(file_id="receipt_1", file_size=12345)],
        )
        with patch("api.index.extract_payment_info", return_value={
            "payment_type": "KBZPay",
            "status": "Success",
            "amount": "50000",
            "from_account": "09111111111",
            "to_account": "09981059064",
            "found_accounts": ["09111111111", "09981059064"],
            "transaction_id": "KBZ2026081201",
            "date_time": "2026-08-12 01:19:00 PM MMT",
            "raw_text": "KBZPay Success",
        }), patch("api.index.upload_screenshot", return_value="https://drive.google.com/file/d/test/view"):
            app.handle_photo(photo_msg)

        # Verify polite pending receipt used KBZPay label and did NOT grant certificate before Admin approval!
        student_msgs = [c[0][1] for c in app.bot.send_message.call_args_list if c[0][0] == uid]
        self.assertTrue(any("KBZPay" in m and ("စစ်ဆေးအတည်ပြု" in m or "စိစစ်" in m) for m in student_msgs), student_msgs)
        app.bot.send_document.assert_not_called()

        # Admins received real-time pending alert card
        admin_msgs = [c for c in app.bot.send_message.call_args_list if c[0][0] in (999001, 999002)]
        self.assertGreaterEqual(len(admin_msgs), 1)

        # 7. Before Admin confirmation, /certificate and cert_menu wait politely & send NO PDF
        app.cmd_certificate(_make_message(text="/certificate Ma Hnin Wai", chat_type="private", chat_id=uid, user_id=uid))
        self.assertIn("စစ်ဆေးအတည်ပြုနေဆဲ", app.bot.send_message.call_args[0][1])
        app.bot.send_document.assert_not_called()

        # 8. Admin opens Pending Donations tab, inspects pending row, and confirms!
        admin_uid = 999001
        pending_cb = MagicMock(id="cb_pend", from_user=_make_user(admin_uid, "Sayar", "Khant", "admin"), message=MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=888), data="adm_pending:0")
        app.handle_callback(pending_cb)
        pend_text = app.bot.edit_message_text.call_args[0][0]
        pend_kb = app.bot.edit_message_text.call_args[1]["reply_markup"]
        self.assertIn("G9A001", pend_text)
        ok_cb_data = next(btn.callback_data for row in pend_kb.keyboard for btn in row if btn.callback_data.startswith("pend_ok:"))

        approve_cb = MagicMock(id="cb_ok", from_user=pending_cb.from_user, message=pending_cb.message, data=ok_cb_data)
        app.handle_callback(approve_cb)

        # Student automatically received polite approval + PDF certificate!
        app.bot.send_document.assert_called_once()
        self.assertEqual(app.bot.send_document.call_args[0][0], uid)
        sent_doc = app.bot.send_document.call_args[0][1]
        self.assertTrue(sent_doc.read().startswith(b"%PDF"))

        # 9. After Admin confirmation, student can also re-issue /certificate with custom name
        app.bot.send_document.reset_mock()
        app.cmd_certificate(_make_message(text="/certificate Ma Hnin Wai", chat_type="private", chat_id=uid, user_id=uid))
        app.bot.send_document.assert_called_once()
        self.assertTrue(app.bot.send_document.call_args[0][1].read().startswith(b"%PDF"))

    def test_webhook_dispatch_and_non_admin_guard(self):
        # Non-admin cannot access /mod_status
        non_admin_msg = _make_message(text="/mod_status", chat_type="private", chat_id=1001, user_id=1001)
        app.cmd_mod_status(non_admin_msg)
        self.assertIn(MSG.NOT_ADMIN, app.bot.send_message.call_args[0][1])

        # Webhook update JSON deserialization works for edited_message & channel_post
        update_json = {
            "update_id": 10001,
            "edited_message": {
                "message_id": 88,
                "date": 1700000000,
                "edit_date": 1700000010,
                "chat": {"id": -100555666, "type": "supergroup", "title": "School Group"},
                "from": {"id": 4444, "is_bot": False, "first_name": "Test"},
                "text": "edited spam https://evil.com",
            },
        }
        upd = telebot.types.Update.de_json(update_json)
        app.bot.process_new_updates([upd])
        app.bot.delete_message.assert_called_with(-100555666, 88)

    def test_certificate_callbacks_and_no_donation_guard(self):
        uid_no_don = 7771
        app.cmd_certificate(_make_message(text="/certificate", chat_type="private", chat_id=uid_no_don, user_id=uid_no_don))
        self.assertIn(MSG.NO_CERTIFICATE, app.bot.send_message.call_args[0][1])

        # Custom certificate name flow for existing donor (mismatched SS vs student amount, older slip date)
        uid_donor = 7772
        self.fake_ss.worksheet("Donations").append_row([
            "2025-01-10 01:00:00 PM MMT", "G10B005", "Grade 10", "Wave",
            "25000", "50000", "2025-01-10 12:55:00 PM MMT",
            "09111111111", "09941197735", "TX_CERT_1",
            "https://drive/1", "donor", str(uid_donor), "mismatch",
        ])
        call_custom = MagicMock()
        call_custom.id = "cb_cc"
        call_custom.from_user = _make_user(uid_donor, "Donor", "", "donor")
        call_custom.message = MagicMock(chat=MagicMock(id=uid_donor, type="private"), message_id=12)
        call_custom.data = "get_cert_custom"
        app.handle_callback(call_custom)
        self.assertEqual(state.get_step(uid_donor), "waiting_cert_name")

        with patch("api.index.cert.generate_certificate_pdf", wraps=cert.generate_certificate_pdf) as mock_gen:
            app.handle_text(_make_message(text="Daw Mya Mya", chat_type="private", chat_id=uid_donor, user_id=uid_donor))
            mock_gen.assert_called_once()
            _, kwargs = mock_gen.call_args
            self.assertEqual(kwargs["amount"], "25000")
            self.assertEqual(kwargs["date_str"], "")
            self.assertEqual(kwargs["name"], "Daw Mya Mya")

        self.assertEqual(state.get_step(uid_donor), "idle")
        app.bot.send_document.assert_called_once()
        self.assertTrue(app.bot.send_document.call_args[0][1].read().startswith(b"%PDF"))

    def test_http_webhook_secret_validation(self):
        class FakeHandler(app.handler):
            def __init__(self, headers, body_bytes):
                self.headers = headers
                self.rfile = io.BytesIO(body_bytes)
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        payload = json.dumps({
            "update_id": 20001,
            "message": {
                "message_id": 91,
                "date": 1700000000,
                "chat": {"id": -100555666, "type": "supergroup", "title": "School Group"},
                "from": {"id": 4445, "is_bot": False, "first_name": "Student"},
                "text": "https://bad-link.com",
            },
        }).encode("utf-8")

        bad_h = FakeHandler({"X-Telegram-Bot-Api-Secret-Token": "wrong", "Content-Length": str(len(payload))}, payload)
        bad_h.do_POST()
        self.assertEqual(bad_h.status_code, 403)
        app.bot.delete_message.assert_not_called()

        ok_h = FakeHandler({"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret", "Content-Length": str(len(payload))}, payload)
        ok_h.do_POST()
        self.assertEqual(ok_h.status_code, 200)
        app.bot.delete_message.assert_called_with(-100555666, 91)

    def test_burmese_admin_panel_categories_and_targeted_media_broadcast(self):
        uid = 5050
        admin_uid = 999001

        def _cb(data_str, caller_uid=admin_uid):
            c = MagicMock()
            c.id = f"cb_{data_str}"
            c.from_user = _make_user(caller_uid, "Admin", "", "admin")
            c.message = MagicMock(chat=MagicMock(id=caller_uid, type="private"), message_id=999)
            c.data = data_str
            return c

        # 1. /start clears bottom menu with ReplyKeyboardRemove and uses InlineKeyboardMarkup only
        app.bot.send_message.reset_mock()
        app.cmd_start(_make_message(text="/start", chat_type="private", chat_id=uid, user_id=uid))
        first_markup = app.bot.send_message.call_args_list[0][1].get("reply_markup")
        welcome_markup = app.bot.send_message.call_args_list[1][1].get("reply_markup")
        self.assertIsInstance(first_markup, telebot.types.ReplyKeyboardRemove)
        self.assertIsInstance(welcome_markup, telebot.types.InlineKeyboardMarkup)
        student_cbs = [btn.callback_data for row in welcome_markup.keyboard for btn in row]
        self.assertIn("begin", student_cbs)
        self.assertIn("cert_menu", student_cbs)
        self.assertNotIn("adm_home_open", student_cbs)

        # Inline cert_menu when no donation exists
        app.handle_callback(_cb("cert_menu", caller_uid=uid))
        self.assertIn(MSG.NO_CERTIFICATE, app.bot.send_message.call_args[0][1])

        # Legacy cached bottom buttons (if tapped once on old device) still work and send ReplyKeyboardRemove
        app.handle_text(_make_message(text=MSG.BTN_DONATE, chat_type="private", chat_id=uid, user_id=uid))
        self.assertIn("Welcome to School Bot", app.bot.send_message.call_args[0][1])
        app.handle_text(_make_message(text=MSG.BTN_CANCEL, chat_type="private", chat_id=uid, user_id=uid))
        self.assertEqual(state.get_step(uid), "idle")
        self.assertIsInstance(app.bot.send_message.call_args[1].get("reply_markup"), telebot.types.ReplyKeyboardRemove)

        # 2. Global admin can /start even when get_chat_member raises (e.g. bot not in ALLOWED_CHAT_ID yet),
        # gets inline Admin button, and NEVER gets ReplyKeyboardMarkup
        with patch.object(app.bot, "get_chat_member", side_effect=RuntimeError("chat lookup unavailable")):
            app.bot.send_message.reset_mock()
            app.cmd_start(_make_message(text="/start", chat_type="private", chat_id=admin_uid, user_id=admin_uid))
        adm_first_mk = app.bot.send_message.call_args_list[0][1].get("reply_markup")
        adm_welcome_mk = app.bot.send_message.call_args_list[1][1].get("reply_markup")
        self.assertIsInstance(adm_first_mk, telebot.types.ReplyKeyboardRemove)
        self.assertIsInstance(adm_welcome_mk, telebot.types.InlineKeyboardMarkup)
        self.assertIn("adm_home_open", [btn.callback_data for row in adm_welcome_mk.keyboard for btn in row])

        # Verify no ReplyKeyboardMarkup was sent across all sends above
        for call in app.bot.send_message.call_args_list:
            self.assertNotIsInstance(call[1].get("reply_markup"), telebot.types.ReplyKeyboardMarkup)

        # Open Admin Panel via inline welcome button (adm_home_open)
        app.handle_callback(_cb("adm_home_open"))
        panel_text = app.bot.send_message.call_args[0][1]
        panel_kb = app.bot.send_message.call_args[1]["reply_markup"]
        self.assertIn("Admin ထိန်းချုပ်ခန်းမ", panel_text)
        panel_cbs = [btn.callback_data for row in panel_kb.keyboard for btn in row]
        self.assertNotIn("adm_keywords", panel_cbs)
        self.assertNotIn("adm_test_mod", panel_cbs)

        # 3. Register and categorize chats into Primary, Middle, High, Schoolwide, Teachers
        sheets.register_monitored_chat(-100111, "G2 Room", "supergroup", "active")
        sheets.register_monitored_chat(-100222, "G7 Room", "supergroup", "active")
        sheets.register_monitored_chat(-100333, "G10 Room", "supergroup", "active")
        sheets.register_monitored_chat(-100444, "Main Channel", "channel", "active")
        sheets.register_monitored_chat(-100555, "Teachers Group", "group", "active")

        app.handle_callback(_cb("chat_setcat:-100111:Primary"))
        app.handle_callback(_cb("chat_setcat:-100222:Middle"))
        app.handle_callback(_cb("chat_setcat:-100333:High"))
        app.handle_callback(_cb("chat_setcat:-100444:Schoolwide"))
        app.handle_callback(_cb("chat_setcat:-100555:Teachers"))

        # Check view has NO detailed toggle buttons
        cat_kb = app.bot.edit_message_text.call_args[1]["reply_markup"]
        cat_cbs = [btn.callback_data for row in cat_kb.keyboard for btn in row]
        self.assertFalse(any(cb.startswith("mod_toggle:") for cb in cat_cbs))
        self.assertIn("chat_remove:-100555", cat_cbs)

        # 4. Targeted photo broadcast to Primary only
        app.handle_callback(_cb("adm_broadcast"))
        app.handle_callback(_cb("bc_target:Primary"))
        self.assertEqual(state.get_step(admin_uid), "admin_broadcast")

        bc_photo = _make_message(
            chat_type="private", chat_id=admin_uid, user_id=admin_uid, message_id=801,
            caption="Primary photo notice", photo=[MagicMock(file_id="bc_p1", file_size=500)],
        )
        app.handle_photo(bc_photo)
        app.bot.copy_message.assert_called_once_with(chat_id=-100111, from_chat_id=admin_uid, message_id=801)
        self.assertIn("Broadcast ပေးပို့ပြီးပါပြီ", app.bot.send_message.call_args[0][1])

        # 5. Targeted PDF/document broadcast to Teachers only
        app.bot.copy_message.reset_mock()
        app.handle_callback(_cb("bc_target:Teachers"))
        pdf_doc = MagicMock(file_name="Notice.pdf", mime_type="application/pdf", file_size=1234, thumbnail=None)
        bc_pdf = _make_message(
            chat_type="private", chat_id=admin_uid, user_id=admin_uid, message_id=802,
            caption="Teachers PDF", document=pdf_doc,
        )
        app.handle_private_media(bc_pdf)
        app.bot.copy_message.assert_called_once_with(chat_id=-100555, from_chat_id=admin_uid, message_id=802)

        # 6. Targeted text broadcast to ALL_CHATS (after removing Middle chat)
        app.bot.copy_message.reset_mock()
        app.handle_callback(_cb("chat_remove:-100222"))
        app.handle_callback(_cb("bc_target:ALL_CHATS"))
        app.handle_text(_make_message(text="Schoolwide text alert", chat_type="private", chat_id=admin_uid, user_id=admin_uid, message_id=803))
        called_targets = {c.kwargs["chat_id"] for c in app.bot.copy_message.call_args_list}
        self.assertEqual(called_targets, {-100111, -100333, -100444, -100555})

    def test_default_k12_guard_allows_homework_pdfs_and_blocks_links_and_nsfw(self):
        hw_chat_id = -100777111

        # 1. Student sends a PDF homework file -> ALLOWED automatically!
        pdf_doc = MagicMock()
        pdf_doc.file_name = "Grade9_Math_Homework.pdf"
        pdf_doc.mime_type = "application/pdf"
        pdf_doc.file_size = 250_000
        pdf_doc.thumbnail = MagicMock(file_id="thumb_pdf")
        pdf_msg = _make_message(chat_type="supergroup", chat_id=hw_chat_id, user_id=1001, message_id=401, document=pdf_doc)
        app.handle_group_message(pdf_msg)
        app.bot.delete_message.assert_not_called()

        # 2. Student sends a warm-lit homework photo on a desk -> ALLOWED!
        im = Image.new("RGB", (200, 200), (195, 145, 110))
        d = ImageDraw.Draw(im)
        d.rectangle([40, 40, 160, 160], fill=(242, 242, 238))
        hw_buf = io.BytesIO()
        im.save(hw_buf, format="JPEG")
        app.bot.download_file.return_value = hw_buf.getvalue()
        hw_photo = _make_message(
            chat_type="supergroup", chat_id=hw_chat_id, user_id=1001, message_id=402,
            photo=[MagicMock(file_id="hw_p1", file_size=2000)],
        )
        app.handle_group_message(hw_photo)
        app.bot.delete_message.assert_not_called()

        # 3. Student sends NSFW PDF filename -> BLOCKED!
        bad_pdf = MagicMock()
        bad_pdf.file_name = "nude_leaks.pdf"
        bad_pdf.mime_type = "application/pdf"
        bad_pdf.file_size = 1000
        bad_pdf.thumbnail = None
        app.handle_group_message(_make_message(chat_type="supergroup", chat_id=hw_chat_id, user_id=1001, message_id=403, document=bad_pdf))
        app.bot.delete_message.assert_called_with(hw_chat_id, 403)

        # 4. Student sends PDF with spam link in caption -> BLOCKED!
        cap_pdf = _make_message(
            chat_type="supergroup", chat_id=hw_chat_id, user_id=1001, message_id=404,
            document=pdf_doc, caption="Download answers https://spam-site.com",
        )
        app.handle_group_message(cap_pdf)
        app.bot.delete_message.assert_called_with(hw_chat_id, 404)

    def test_quick_add_deep_links_register_and_burmese_onboarding_card(self):
        admin_uid = 999001

        def _cb(data_str):
            c = MagicMock()
            c.id = f"cb_{data_str}"
            c.from_user = _make_user(admin_uid, "Admin", "", "admin")
            c.message = MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=600)
            c.data = data_str
            return c

        app.handle_callback(_cb("adm_add_chat"))
        kb = app.bot.edit_message_text.call_args[1]["reply_markup"]
        urls = [btn.url for row in kb.keyboard for btn in row if getattr(btn, "url", None)]
        self.assertTrue(any("startgroup=guard&admin=delete_messages+restrict_members" in u for u in urls), urls)
        self.assertTrue(any("startchannel&admin=delete_messages+post_messages+edit_messages" in u for u in urls), urls)

        app.handle_callback(_cb("adm_register_chat"))
        self.assertEqual(state.get_step(admin_uid), "admin_register_chat")
        fwd_msg = _make_message(text="fwd post", chat_type="private", chat_id=admin_uid, user_id=admin_uid)
        fwd_msg.forward_from_chat = _make_chat(-100888999, "supergroup", "G10 Homework")
        app.handle_text(fwd_msg)
        self.assertEqual(state.get_step(admin_uid), "idle")
        self.assertIn("G10 Homework", app.bot.send_message.call_args[0][1])

        adm_member = MagicMock()
        adm_member.status = "administrator"
        adm_member.can_delete_messages = True
        adm_member.can_restrict_members = True
        app.bot.get_chat_member.return_value = adm_member

        ev = MagicMock()
        ev.chat = _make_chat(-100999777, "supergroup", "Grade 11 Physics")
        ev.new_chat_member = adm_member
        ev.from_user = _make_user(admin_uid, "Admin", "", "admin")
        app.handle_my_chat_member(ev)

        onboard_text = app.bot.send_message.call_args[0][1]
        onboard_kb = app.bot.send_message.call_args[1]["reply_markup"]
        self.assertIn("Grade 11 Physics", onboard_text)
        self.assertIn("K-12 လုံခြုံရေး ချိတ်ဆက်ပြီးပါပြီ", onboard_text)
        cbs = [btn.callback_data for row in onboard_kb.keyboard for btn in row]
        for cat in ("Primary", "Middle", "High", "Schoolwide", "Teachers"):
            self.assertIn(f"chat_setcat:-100999777:{cat}", cbs)

    def test_admin_edit_amount_reject_and_cron_endpoint(self):
        import api.cron as cron_mod

        admin_uid = 999001
        stu_edit = 6001
        stu_rej = 6002

        sheets.append_donation("G9B001", "Grade 9", "Wave", "20000", "35000", "2026-12-20 01:00:00 PM MMT", "091", "0994", "TXE1", "https://d/e1", "stuedit", stu_edit)
        sheets.append_donation("G9B002", "Grade 9", "KBZ", "40000", "40000", "2026-12-20 02:00:00 PM MMT", "092", "0998", "TXR1", "https://d/r1", "sturej", stu_rej)
        pending = sheets.get_pending_donations()
        self.assertEqual(len(pending), 2)

        def _cb(data_str):
            c = MagicMock()
            c.id = f"cb_{data_str}"
            c.from_user = _make_user(admin_uid, "Sayar", "Khant", "admin")
            c.message = MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=701)
            c.data = data_str
            return c

        # 1. Admin edits amount -> confirms modified 35000 -> cert uses 35000!
        app.handle_callback(_cb(f"pend_edit:{pending[0]['row_num']}"))
        self.assertEqual(state.get_step(admin_uid), "admin_edit_amount")
        with patch("api.index.cert.generate_certificate_pdf", wraps=cert.generate_certificate_pdf) as mock_gen:
            app.handle_text(_make_message(text="35,000", chat_type="private", chat_id=admin_uid, user_id=admin_uid))
            mock_gen.assert_called_once()
            self.assertEqual(mock_gen.call_args[1]["amount"], "35000")
        self.assertEqual(state.get_step(admin_uid), "idle")
        app.bot.send_document.assert_called_once()

        # 2. Admin rejects second pending -> student notified politely & blocked from cert!
        app.bot.send_document.reset_mock()
        app.handle_callback(_cb(f"pend_rej:{pending[1]['row_num']}"))
        rej_msgs = [c[0][1] for c in app.bot.send_message.call_args_list if c[0][0] == stu_rej]
        self.assertTrue(any("အတည်မပြုနိုင်သေးပါ" in m for m in rej_msgs), rej_msgs)
        app.cmd_certificate(_make_message(text="/certificate", chat_type="private", chat_id=stu_rej, user_id=stu_rej))
        app.bot.send_document.assert_not_called()

        # 3. Admin monthly sync button works
        app.handle_callback(_cb("adm_sync_month"))
        self.assertIn("Monthly Total", app.bot.edit_message_text.call_args[0][0])

        # 4. Cron endpoint /api/cron initializes monthly sheet and returns 200 JSON
        class FakeCronHandler(cron_mod.handler):
            def __init__(self, headers):
                self.headers = headers
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        with patch.dict(os.environ, {"CRON_SECRET": "cron-secret-123"}):
            unauth = FakeCronHandler({})
            unauth.do_GET()
            self.assertEqual(unauth.status_code, 401)

            auth = FakeCronHandler({"Authorization": "Bearer cron-secret-123"})
            auth.do_GET()
            self.assertEqual(auth.status_code, 200)
            payload = json.loads(auth.wfile.getvalue().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["current_month_tab"], sheets.month_tab_name())

            # Also verify api/index.py handler GET /api/cron dispatch (for single-entrypoint Vercel routing)
            class FakeIndexCron(app.handler):
                def __init__(self):
                    self.path = "/api/cron"
                    self.headers = {"Authorization": "Bearer cron-secret-123"}
                    self.wfile = io.BytesIO()
                    self.status_code = None

                def send_response(self, code, message=None):
                    self.status_code = code

                def send_header(self, keyword, value):
                    pass

                def end_headers(self):
                    pass

            idx_cron = FakeIndexCron()
            idx_cron.do_GET()
            self.assertEqual(idx_cron.status_code, 200)
            idx_payload = json.loads(idx_cron.wfile.getvalue().decode("utf-8"))
            self.assertTrue(idx_payload["ok"])
            self.assertIn("synced_months", idx_payload)

    def test_all_sheets_decorated_like_monthly_and_classes_from_payments(self):
        # Populate Payment Accounts with Active, Inactive, and Missing-number classes
        ws_acc = self.fake_ss.worksheet("Payment Accounts")
        ws_acc.append_row(["Grade 10", "Daw Aye", "09981059064", "", "", "", "", "TRUE"])
        ws_acc.append_row(["Grade 11", "Daw Aye", "09981059064", "", "", "", "", "FALSE"])  # inactive!
        ws_acc.append_row(["Grade 12", "Daw Aye", "", "", "", "", "", "TRUE"])              # no account number!

        # Decorate EVERY tab across the spreadsheet into Banner + Summary + Table format
        decorated = sheets.decorate_all_sheets()
        for expected_tab in (
            "Donations", "Admins", "Payment Accounts", "Users",
            "Monitored Chats", "Moderation Settings", "Moderation Logs", "Settings", "Admin Logs",
        ):
            self.assertIn(expected_tab, decorated)
            rows = self.fake_ss.worksheet(expected_tab).rows
            self.assertTrue(rows[0][0].startswith(("🏛️", "👨‍💼", "💳", "👥", "🛡️", "⚙️", "📜", "🔧", "🗂️")), rows[0])
            self.assertEqual(rows[1][0], "Summary Category")
            self.assertTrue(str(rows[2][1]).startswith("="), f"Expected KPI formula in {expected_tab}: {rows[2]}")

        # Verify Donations has the exact same 6-row summary formula block as Monthly sheets
        don_rows = self.fake_ss.worksheet("Donations").rows
        self.assertIn('=SUMIFS(P11:P, O11:O, "Confirmed")', don_rows[2][1])
        self.assertEqual(don_rows[9][0], "Submitted At")

        # Verify Payment Accounts only exposes Active classes with payment numbers after Student ID!
        uid = 6100
        sheets.register_user(uid, "mgmg_id")
        app.bot.send_message.reset_mock()
        app.handle_text(_make_message(text="g10b007", chat_type="private", chat_id=uid, user_id=uid, username="mgmg_id"))
        self.assertEqual(state.get_step(uid), "waiting_class")
        cls_kb = app.bot.send_message.call_args[1]["reply_markup"]
        cls_cbs = [btn.callback_data for row in cls_kb.keyboard for btn in row]
        self.assertIn("class:Grade 9", cls_cbs)
        self.assertIn("class:Grade 10", cls_cbs)
        self.assertNotIn("class:Grade 11", cls_cbs)
        self.assertNotIn("class:Grade 12", cls_cbs)
        self.assertIn("cancel", cls_cbs)

        # Simulate Vercel cold-start (wiping in-memory RAM state mid-flow) -> recovers from Users sheet!
        state._states.clear()
        self.assertEqual(state.get_step(uid), "waiting_class")
        self.assertEqual(state.get_data(uid).get("student_id"), "G10B007")

        call_cls = MagicMock(id="cb_c10", from_user=_make_user(uid, "Mg", "Mg", "mgmg_id"), message=MagicMock(chat=MagicMock(id=uid, type="private"), message_id=91), data="class:Grade 10")
        app.handle_callback(call_cls)
        self.assertEqual(state.get_step(uid), "waiting_method")

    def test_annual_sheet_due_after_dec30_and_charts_dashboard(self):
        from datetime import datetime

        # 1. Verify exact "after December 30 every year" automation trigger logic
        dec30 = datetime(2027, 12, 30, 23, 55, tzinfo=sheets._MMT_TZ)
        dec31 = datetime(2027, 12, 31, 0, 5, tzinfo=sheets._MMT_TZ)
        self.assertFalse(sheets.is_annual_sheet_due(2027, dec30))
        self.assertTrue(sheets.is_annual_sheet_due(2027, dec31))
        self.assertTrue(sheets.is_annual_sheet_due(2026, dec31))

        # On Dec 30 2027, 2027 Annual is NOT created yet; on Dec 31 2027 it IS created automatically!
        with patch("lib.sheets._mmt_now", return_value=dec30):
            sheets.sync_due_annual_sheets()
        self.assertNotIn("2027 Annual", self.fake_ss.tabs)

        with patch("lib.sheets._mmt_now", return_value=dec31):
            sheets.sync_due_annual_sheets()
        self.assertIn("2027 Annual", self.fake_ss.tabs)

        # 2. Populate 2026 donations across multiple months & classes and verify 2026 Annual + Charts
        sheets.append_donation("G9A001", "Grade 9", "KBZ", "50000", "50000", "2026-11-15 10:00:00 AM MMT", "091", "0998", "TXN1", "https://d/n1", "stu1", 7001, status="Confirmed", confirmed_amount="50000", submitted_at="2026-11-15 10:00:00 AM MMT")
        sheets.append_donation("G10A002", "Grade 10", "Wave", "30000", "30000", "2026-12-21 11:00:00 AM MMT", "092", "0994", "TXD9", "https://d/d9", "stu2", 7002, status="Confirmed", confirmed_amount="30000", submitted_at="2026-12-21 11:00:00 AM MMT")

        self.fake_ss.batch_calls.clear()
        res_2026 = sheets.sync_annual_sheet(2026)
        self.assertEqual(res_2026["tab_title"], "2026 Annual")
        self.assertEqual(res_2026["annual_total_ks"], 80000)
        self.assertEqual(res_2026["kbz_total_ks"], 50000)
        self.assertEqual(res_2026["wave_total_ks"], 30000)
        self.assertEqual(res_2026["by_class"], {"Grade 9": 50000, "Grade 10": 30000})

        ann_rows = self.fake_ss.worksheet("2026 Annual").rows
        self.assertEqual(ann_rows[12][0], "January")
        self.assertEqual(ann_rows[22][:3], ["November", "50000", "50000"])
        self.assertEqual(ann_rows[23][:4], ["December", "30000", "0", "30000"])
        self.assertEqual(ann_rows[24][0], "ANNUAL TOTAL")

        # Verify batch_update emitted hideGridlines, Roboto font, and all 3 embedded chart specs with valid axis rules
        all_reqs = [req for call in self.fake_ss.batch_calls for req in call.get("requests", [])]
        add_charts = [r["addChart"]["chart"]["spec"] for r in all_reqs if "addChart" in r]
        self.assertEqual(len(add_charts), 3)
        self.assertTrue(any("pieChart" in s for s in add_charts))
        col_charts = [s["basicChart"] for s in add_charts if "basicChart" in s and s["basicChart"]["chartType"] == "COLUMN"]
        bar_charts = [s["basicChart"] for s in add_charts if "basicChart" in s and s["basicChart"]["chartType"] == "BAR"]
        self.assertEqual(col_charts[0]["stackedType"], "STACKED")
        self.assertEqual(col_charts[0]["series"][0]["targetAxis"], "LEFT_AXIS")
        self.assertEqual(bar_charts[0]["series"][0]["targetAxis"], "BOTTOM_AXIS")

        # 3. Admin callback adm_annual displays full Annual summary
        admin_uid = 999001
        cb = MagicMock(id="cb_ann", from_user=_make_user(admin_uid, "Sayar", "Khant", "admin"), message=MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=950), data="adm_annual")
        app.handle_callback(cb)
        msg_text = app.bot.edit_message_text.call_args[0][0]
        self.assertIn("2026 Annual", msg_text)
        self.assertIn("80,000 Ks", msg_text)

    def test_isolated_multi_account_audit_admin_logs_logos_and_no_bar_chart_emoji(self):
        from datetime import datetime

        # 1. Configure multiple isolated KBZPay & WavePay accounts across classes
        ws_acc = self.fake_ss.worksheet("Payment Accounts")
        ws_acc.append_row(["Grade 10", "U Kyaw", "09111222333", "Daw Mya", "09444555666", "", "", "TRUE"])

        # Add confirmed donations to two distinct KBZ accounts and two distinct Wave accounts + one NUG
        ts_dec = "2026-12-22 10:00:00 AM MMT"
        sheets.append_donation("G9A010", "Grade 9", "KBZ", "20000", "20000", ts_dec, "0990", "09981059064", "TXK1", "https://d/k1", "s1", 8001, status="Confirmed", confirmed_amount="20000", submitted_at=ts_dec)
        sheets.append_donation("G10A020", "Grade 10", "KBZ", "30000", "30000", ts_dec, "0991", "09111222333", "TXK2", "https://d/k2", "s2", 8002, status="Confirmed", confirmed_amount="30000", submitted_at=ts_dec)
        sheets.append_donation("G9A030", "Grade 9", "Wave", "15000", "15000", ts_dec, "0992", "09941197735", "TXW1", "https://d/w1", "s3", 8003, status="Confirmed", confirmed_amount="15000", submitted_at=ts_dec)
        sheets.append_donation("G10A040", "Grade 10", "Wave", "25000", "25000", ts_dec, "0993", "09444555666", "TXW2", "https://d/w2", "s4", 8004, status="Confirmed", confirmed_amount="25000", submitted_at=ts_dec)
        sheets.append_donation("G9A050", "Grade 9", "NUG", "10000", "10000", ts_dec, "n99", "sayarkhant*nugpay.app", "TXN1", "https://d/n1", "s5", 8005, status="Confirmed", confirmed_amount="10000", submitted_at=ts_dec)

        with patch("lib.sheets._mmt_now", return_value=datetime(2026, 12, 22, 12, 0, tzinfo=sheets._MMT_TZ)):
            summary = sheets.sync_month_sheet(2026, 12)
            stats_txt = app._build_stats_text()

        # Verify isolated totals per account and aggregated provider sums
        self.assertEqual(summary["kbz_total_ks"], 50000)
        self.assertEqual(summary["wave_total_ks"], 40000)
        self.assertEqual(summary["nug_total_ks"], 10000)
        self.assertEqual(summary["monthly_total_ks"], 100000)
        by_acc = {(a["method"], a["account_number"]): a["confirmed_ks"] for a in summary["by_account"]}
        self.assertEqual(by_acc[("KBZ", "09981059064")], 20000)
        self.assertEqual(by_acc[("KBZ", "09111222333")], 30000)
        self.assertEqual(by_acc[("Wave", "09941197735")], 15000)
        self.assertEqual(by_acc[("Wave", "09444555666")], 25000)

        # Verify Google Sheet "2026 December" rows isolate KBZ, Wave, NUG with Brand badges, subtotals & audit block
        ws_dec = self.fake_ss.worksheet("2026 December")
        rows_b = [r[1] if len(r) > 1 else "" for r in ws_dec.rows]
        kbz_sub_idx = rows_b.index("🟦 KBZPay Subtotal")
        wave_sub_idx = rows_b.index("🟨 WavePay Subtotal")
        nug_sub_idx = rows_b.index("🔷 NUGPay Subtotal")
        self.assertLess(kbz_sub_idx, wave_sub_idx)
        self.assertLess(wave_sub_idx, nug_sub_idx)
        self.assertEqual(ws_dec.rows[11][0], "🟦 K PAY")
        self.assertIn('=SUMIFS(P', ws_dec.rows[11][4])
        self.assertIn(', I', ws_dec.rows[11][4])
        self.assertIn(', D12,', ws_dec.rows[11][4])
        self.assertEqual(ws_dec.rows[kbz_sub_idx][4], f"=SUM(E12:E{kbz_sub_idx})")
        self.assertEqual(ws_dec.rows[wave_sub_idx][4], f"=SUM(E{kbz_sub_idx + 2}:E{wave_sub_idx})")
        audit_kbz_idx = rows_b.index("🟦 All KBZPay Accounts Sum")
        grand_idx = rows_b.index("💰 FINAL GRAND TOTAL (All KBZ + Wave + NUG)")
        self.assertEqual(ws_dec.rows[audit_kbz_idx][4], f"=E{kbz_sub_idx + 1}")
        self.assertTrue(ws_dec.rows[grand_idx][4].startswith("=SUM(E"))

        # Verify Telegram stats isolates KBZ / Wave / NUG with provider subtotals & Final Grand Total
        self.assertIn("KBZPay Accounts (Isolated)", stats_txt)
        self.assertIn("<b>All KBZPay Sum: 50,000 Ks</b>", stats_txt)
        self.assertIn("WavePay Accounts (Isolated)", stats_txt)
        self.assertIn("<b>All WavePay Sum: 40,000 Ks</b>", stats_txt)
        self.assertIn("FINAL GRAND TOTAL: 100,000 Ks", stats_txt)

        # 2. Verify Admin Logs recording + adm_admin_logs view
        admin_uid = 999001
        app.handle_callback(MagicMock(id="cb_sync", from_user=_make_user(admin_uid, "Sayar", "Khant", "admin"), message=MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=951), data="adm_sync_month"))
        logs = sheets.get_recent_admin_logs(limit=10)
        self.assertTrue(any(l.get("Action") == "SYNC_SHEETS" for l in logs), logs)

        app.bot.edit_message_text.reset_mock()
        app.handle_callback(MagicMock(id="cb_alogs", from_user=_make_user(admin_uid, "Sayar", "Khant", "admin"), message=MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=952), data="adm_admin_logs"))
        alogs_txt = app.bot.edit_message_text.call_args[0][0]
        self.assertIn("SYNC_SHEETS", alogs_txt)

        # 3. Verify GET /api/index?logo=kbz|wave|nug returns valid PNG image bytes
        class FakeLogoHandler(app.handler):
            def __init__(self, path):
                self.path = path
                self.headers = {}
                self.wfile = io.BytesIO()
                self.status_code = None
                self.resp_headers = {}

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                self.resp_headers[keyword] = value

            def end_headers(self):
                pass

        for k in ("kbz", "wave", "nug", "banner"):
            h = FakeLogoHandler(f"/api/index?logo={k}")
            h.do_GET()
            self.assertEqual(h.status_code, 200)
            self.assertEqual(h.resp_headers.get("Content-Type"), "image/png")
            self.assertTrue(h.wfile.getvalue().startswith(b"\x89PNG\r\n\x1a\n"))

        # 4. Verify zero barred 📊 emojis remain across code & Burmese guide
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in ("api/index.py", "lib/messages.py", "lib/sheets.py", "BOT_GUIDE_MM.md"):
            with open(os.path.join(root, rel), "r", encoding="utf-8") as fh:
                self.assertNotIn("📊", fh.read(), rel)

    def test_millisecond_refresh_commands_and_logos_everywhere_in_bot(self):
        import api.refresh as refresh_mod

        # 1. Sub-second TTLs guarantee automatic rapid propagation (< 0.5s)
        self.assertLessEqual(sheets._ACCOUNTS_TTL, 0.5)
        self.assertLessEqual(sheets._SETTINGS_TTL, 0.5)

        # Warm caches, then add a new Class & Account row in Google Sheets
        self.assertEqual(sheets.get_all_classes(), ["Grade 9"])
        ws_acc = self.fake_ss.worksheet("Payment Accounts")
        ws_acc.append_row(["Grade 11", "Sayama Nu", "09555666777", "", "", "", "", "TRUE"])

        # Immediate adm_refresh clears caches in <50ms, reloads new Class, and syncs bot commands!
        admin_uid = 999001
        cb_ref = MagicMock(
            id="cb_ref",
            from_user=_make_user(admin_uid, "Sayar", "Khant", "admin"),
            message=MagicMock(chat=MagicMock(id=admin_uid, type="private"), message_id=980),
            data="adm_refresh",
        )
        app.handle_callback(cb_ref)
        ref_txt = app.bot.edit_message_text.call_args[0][0]
        self.assertIn("Refresh", ref_txt)
        self.assertIn("ms", ref_txt)
        app.bot.set_my_commands.assert_called()
        self.assertIn("Grade 11", sheets.get_all_classes())

        # /refresh command and GET /api/refresh also work cleanly and log REFRESH_CACHES
        app.bot.send_message.reset_mock()
        app.cmd_refresh(_make_message(text="/refresh", chat_type="private", chat_id=admin_uid, user_id=admin_uid))
        self.assertIn("ms", app.bot.send_message.call_args[0][1])

        class FakeRefreshHandler(refresh_mod.handler):
            def __init__(self):
                self.headers = {}
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        rh = FakeRefreshHandler()
        rh.do_GET()
        self.assertEqual(rh.status_code, 200)
        r_json = json.loads(rh.wfile.getvalue().decode("utf-8"))
        self.assertTrue(r_json["ok"])
        self.assertEqual(r_json["accounts_count"], 2)

        # 2. Verify /accounts uses composite logo banner + brand icons (🟦/🟨/🔷) + Refresh button
        app.bot.send_photo.reset_mock()
        app.cmd_accounts(_make_message(text="/accounts", chat_type="private", chat_id=admin_uid, user_id=admin_uid))
        app.bot.send_photo.assert_called_once()
        cap = app.bot.send_photo.call_args[1]["caption"]
        self.assertIn("🟦 KBZPay", cap)
        self.assertIn("09555666777", cap)

        # 3. Verify /donate command + class: shows 3-logo banner + method: caches Telegram file_id!
        app.cmd_donate(_make_message(text="/donate", chat_type="private", chat_id=8500, user_id=8500))
        self.assertEqual(state.get_step(8500), "waiting_student_id")
        state.update_data(8500, student_id="G11A001")

        # On second banner send (class: after /accounts), it uses cached file_id immediately in ms!
        app.bot.send_photo.reset_mock()
        app.handle_callback(MagicMock(id="cb_c11", from_user=_make_user(8500, "S", "K", "sk"), message=MagicMock(chat=MagicMock(id=8500, type="private"), message_id=985), data="class:Grade 11"))
        self.assertEqual(state.get_step(8500), "waiting_method")
        app.bot.send_photo.assert_called_once()
        self.assertEqual(app.bot.send_photo.call_args[0][1], "cached_fid_1")
        self.assertIn(("methods_banner.png", False), app._PHOTO_FILE_ID_CACHE)

        # Second call to method:KBZ uses cached Telegram file_id (no disk read)
        app.bot.send_photo.reset_mock()
        app.handle_callback(MagicMock(id="cb_mk1", from_user=_make_user(8500, "S", "K", "sk"), message=MagicMock(chat=MagicMock(id=8500, type="private"), message_id=986), data="method:KBZ"))
        self.assertIsNotNone(app._PHOTO_FILE_ID_CACHE.get(("kbzpay_card.png", True)))
        app.bot.send_photo.reset_mock()
        app.handle_callback(MagicMock(id="cb_mk2", from_user=_make_user(8500, "S", "K", "sk"), message=MagicMock(chat=MagicMock(id=8500, type="private"), message_id=987), data="method:KBZ"))
        self.assertEqual(app.bot.send_photo.call_args[0][1], "cached_fid_1")


class TestEnterpriseUpgrades(unittest.TestCase):
    """
    Comprehensive tests for the 5 Enterprise School Assistant upgrades:
      1. Signed QR Certificate Verification (`lib/cert.py` + `api/verify.py`)
      2. Perceptual Image Hashing (`lib/phash.py`) & Anti-Edit OCR check in `api/index.py`
      3. Distributed Redis / Vercel KV state + rate limit with RAM/Sheets fallback (`lib/state.py`)
      4. Homework group $0-cost NSFW guard -> Safety Reports -> Admin Approve Delete (`lib/moderation.py`)
      5. Telegram Mini App HMAC auth, Bootstrap JSON, and 1-Tap Admin POST actions (`api/webapp.py`)
    """

    def setUp(self):
        state._states.clear()
        state._rate_limits.clear()
        state._strikes.clear()
        moderation._warn_cooldowns.clear()
        security.clear_security_caches()
        sheets.clear_caches()

        self.fake_ss = FakeSpreadsheet({
            "Donations": [sheets._DONATIONS_HEADERS],
            "Payment Accounts": [
                sheets._ACCOUNTS_HEADERS,
                ["Grade 10", "Sayar Khant", "09123456789", "Wave Khant", "09987654321", "NUG Khant", "NUG9988", "TRUE"],
            ],
            "Settings": [
                ["Key", "Value"],
                ["fundraising_goal_ks", "2000000"],
                ["fundraising_class_goal_ks", "500000"],
                ["thank_you_message", "Thanks {student_id} {class_name} {method} {amount} {account_name} {transaction_id} {date_time}"],
            ],
            "Users": [["User ID", "Username", "First Seen"]],
        })

        self.patch_ss = patch("lib.sheets._get_spreadsheet", return_value=self.fake_ss)
        self.patch_ss.start()

        self.orig_bot = app.bot

    def tearDown(self):
        app.bot = self.orig_bot
        self.patch_ss.stop()

    def _make_receipt_png(self, editor_software: str = "") -> bytes:
        img = Image.new("RGB", (520, 820), color=(248, 250, 252))
        d = ImageDraw.Draw(img)
        # Distinct asymmetric visual blocks across status bar, card header, amount badge, footer
        d.rectangle([0, 0, 520, 70], fill=(15, 23, 42))
        d.rectangle([28, 100, 492, 230], fill=(37, 99, 235))
        d.ellipse([200, 120, 320, 210], fill=(250, 204, 21))
        d.rectangle([36, 260, 484, 520], fill=(255, 255, 255), outline=(148, 163, 184), width=3)
        d.rectangle([60, 300, 340, 345], fill=(30, 41, 59))
        d.rectangle([60, 370, 240, 415], fill=(16, 185, 129))
        d.rectangle([260, 430, 450, 485], fill=(239, 68, 68))
        d.rectangle([0, 740, 520, 820], fill=(226, 232, 240))
        buf = io.BytesIO()
        if editor_software:
            exif = img.getexif()
            exif[305] = editor_software
            img.save(buf, format="PNG", exif=exif)
        else:
            img.save(buf, format="PNG")
        return buf.getvalue()

    def _sign_webapp_init_data(self, user_obj: dict, auth_date: int | None = None) -> str:
        import hashlib, hmac
        from urllib.parse import urlencode
        ts = int(auth_date if auth_date is not None else __import__("time").time())
        pairs = {
            "auth_date": str(ts),
            "query_id": "AAEAAAE",
            "user": json.dumps(user_obj, separators=(",", ":")),
        }
        check_lines = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", b"123456:TEST_TOKEN", hashlib.sha256).digest()
        sig = hmac.new(secret, check_lines.encode("utf-8"), hashlib.sha256).hexdigest()
        pairs["hash"] = sig
        return urlencode(pairs)

    def test_qr_certificate_verification_and_verify_portal(self):
        from lib import cert, sheets
        from api import verify as verify_mod

        sid = "G10A009"
        amount = "50000"
        date_text = "2026-12-26"
        tx_id = "KBZ2026999111"

        pdf_bytes = cert.generate_certificate_pdf(
            name="Ma Su Myat",
            amount=amount,
            date_str=date_text,
            student_id=sid,
            tx_id=tx_id,
        )
        self.assertIsNotNone(pdf_bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        url = cert.build_verify_url(sid, amount, date_text, tx_id=tx_id, recipient="Ma Su Myat")
        self.assertIn("/api/verify?", url)
        self.assertIn(f"sid={sid}", url)

        sig = cert.make_cert_signature(sid, amount, date_text, tx_id)
        self.assertTrue(cert.verify_cert_signature(sid, amount, date_text, tx_id, sig))
        # Tampering with amount, student ID, or signature must fail cryptographic verification
        self.assertFalse(cert.verify_cert_signature(sid, "999999", date_text, tx_id, sig))
        self.assertFalse(cert.verify_cert_signature("G10A999", amount, date_text, tx_id, sig))
        self.assertFalse(cert.verify_cert_signature(sid, amount, date_text, tx_id, "0" * 16))

        # Confirmed donation in sheet should report Verified status on portal
        sheets.append_donation(sid, "Grade 10", "KBZPay", "50000", "50000", date_text, "0900", "09123456789", tx_id, "https://drive.google.com/file/d/abc1234567890/view", "Ma Su Myat", 777111)
        sheets.confirm_donation(2, "Sayar Khant", confirmed_amount="50000")

        class FakeVerifyHandler(verify_mod.handler):
            def __init__(self, path: str):
                self.path = path
                self.headers = {}
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        valid_path = url.replace("https://donate-for-school.vercel.app", "")
        vh = FakeVerifyHandler(valid_path)
        vh.do_GET()
        self.assertEqual(vh.status_code, 200)
        body_ok = vh.wfile.getvalue().decode("utf-8")
        self.assertIn("AUTHENTIC SCHOOL CERTIFICATE", body_ok)
        self.assertIn("Verified in School Ledger (Confirmed)", body_ok)
        self.assertIn(sid, body_ok)

        # Tampered query returns HTTP 400 and invalid warning
        import re as _re
        tampered_path = _re.sub(r"amt=[^&]+", "amt=999999", valid_path)
        vh_bad = FakeVerifyHandler(tampered_path)
        vh_bad.do_GET()
        self.assertEqual(vh_bad.status_code, 400)
        self.assertIn("INVALID OR TAMPERED CERTIFICATE", vh_bad.wfile.getvalue().decode("utf-8"))

        # Empty query returns 400
        vh_400 = FakeVerifyHandler("/api/verify")
        vh_400.do_GET()
        self.assertEqual(vh_400.status_code, 400)

    def test_phash_anti_edit_cropped_receipt_and_exif_detection(self):
        from lib import phash, sheets, state
        from api import index as app

        orig_bytes = self._make_receipt_png(editor_software="Adobe Photoshop 2025")
        dh, cdh = phash.compute_image_hashes(orig_bytes)
        self.assertEqual(len(dh), 16)
        self.assertEqual(len(cdh), 16)

        flags = phash.detect_editor_metadata(orig_bytes)
        self.assertTrue(any("photoshop" in f.lower() for f in flags), f"Expected Photoshop flag, got {flags}")

        # Crop top status bar + bottom navigation bar and re-save as JPEG (simulating screenshot crop/resave)
        im = Image.open(io.BytesIO(orig_bytes))
        cropped = im.crop((0, 35, im.width, im.height - 45))
        crop_buf = io.BytesIO()
        cropped.save(crop_buf, format="JPEG", quality=82)
        cropped_bytes = crop_buf.getvalue()

        res = phash.analyze_receipt_integrity(
            image_bytes=cropped_bytes,
            entered_amount="50000",
            extracted={"amount": "50000", "transaction_id": "NEW_FAKE_TX", "date_time": "2026-12-26 10:00"},
            known_hashes=[{
                "student_id": "G10A001",
                "tx_id": "ORIG_TX_001",
                "dhash": dh,
                "center_dhash": cdh,
            }],
        )
        self.assertTrue(res["is_duplicate_image"])
        self.assertEqual(res["matched_sid"], "G10A001")
        self.assertLessEqual(res["match_distance"], 8)

        # Save hash into Sheet and verify end-to-end handle_photo blocks cropped duplicate!
        sheets.save_receipt_hash("G10A001", "ORIG_TX_001", dh, cdh, ", ".join(flags), 777222)
        self.assertEqual(len(sheets.get_known_receipt_hashes()), 1)

        app.bot = MagicMock()
        app.bot.get_file.return_value = MagicMock(file_path="photos/cropped.jpg")
        app.bot.download_file.return_value = cropped_bytes
        app.bot.send_message.side_effect = lambda cid, txt, **kw: MagicMock(message_id=900)

        uid = 777333
        state.set_step(uid, "waiting_screenshot")
        state.update_data(
            uid,
            student_id="G10A002",
            class_name="Grade 10",
            method="KBZPay",
            entered_amount="50000",
            account_name="Sayar Khant",
            account_number="09123456789",
        )
        msg = _make_message(chat_type="private", chat_id=uid, user_id=uid)
        msg.photo = [MagicMock(file_id="ph_crop", file_size=5000)]

        with patch("api.index.extract_payment_info", return_value={
            "status": "Success",
            "amount": "50000",
            "transaction_id": "FAKE_EDIT_999",
            "to_account": "09123456789",
            "from_account": "09777888999",
            "date_time": "2026-12-26 11:00",
            "raw_text": "Success 50000",
        }):
            app.handle_photo(msg)

        sent_texts = " ".join(str(c[0][1]) for c in app.bot.send_message.call_args_list)
        self.assertIn("pHash", sent_texts)
        self.assertIn("ORIG_TX_001", sent_texts)
        self.assertEqual(sheets.get_pending_donations(), [])

    def test_distributed_kv_redis_state_and_rate_limit(self):
        from lib import state

        kv_store: dict[str, str] = {}

        def fake_kv_request(*cmd_parts):
            op = str(cmd_parts[0]).upper()
            key = str(cmd_parts[1])
            if op == "GET":
                return kv_store.get(key)
            if op == "SET":
                kv_store[key] = str(cmd_parts[2])
                return "OK"
            if op == "DEL":
                existed = 1 if key in kv_store else 0
                kv_store.pop(key, None)
                return existed
            if op == "TTL":
                return 12 if key in kv_store else -2
            if op == "INCR":
                nxt = int(kv_store.get(key, "0")) + 1
                kv_store[key] = str(nxt)
                return nxt
            if op == "EXPIRE":
                return 1 if key in kv_store else 0
            return None

        # Fallback mode when env vars absent
        with patch.object(state, "_kv_config", return_value=("", "")):
            self.assertFalse(state.is_distributed_enabled())
            self.assertEqual(state.backend_name(), "memory_sheets")

        # Distributed mode with Redis/KV REST
        with patch.object(state, "_kv_config", return_value=("https://kv.example.upstash.io", "kv-token")), \
             patch.object(state, "_kv_request", side_effect=fake_kv_request), \
             patch("lib.sheets.save_user_session") as mock_sheet_save, \
             patch("lib.sheets.load_user_session") as mock_sheet_load:
            self.assertTrue(state.is_distributed_enabled())
            self.assertEqual(state.backend_name(), "redis_kv")

            state.set_step(55100, "waiting_amount")
            state.update_data(55100, student_id="G10K01")
            state._states.clear()  # Simulate cold serverless container!
            self.assertEqual(state.get_step(55100), "waiting_amount")
            self.assertEqual(state.get_data(55100).get("student_id"), "G10K01")
            mock_sheet_save.assert_not_called()
            mock_sheet_load.assert_not_called()

            # Distributed TTL rate limit
            self.assertIsNone(state.check_rate_limit(55100, limit_seconds=15))
            state.record_submission(55100, limit_seconds=15)
            state._rate_limits.clear()
            wait = state.check_rate_limit(55100, limit_seconds=15)
            self.assertEqual(wait, 12)

            # Distributed strikes
            self.assertEqual(state.add_strike(-100999, 55100), 1)
            self.assertEqual(state.add_strike(-100999, 55100), 2)
            state._strikes.clear()
            self.assertEqual(state.get_strikes(-100999, 55100), 2)
            state.reset_strikes(-100999, 55100)

            state.reset(55100)
            self.assertEqual(state.get_step(55100), "idle")

    def test_homework_zero_cost_guard_reports_and_admin_approval_deletion(self):
        from lib import moderation, phash, sheets
        from api import index as app

        hw_cid = -100777888999
        sheets.register_monitored_chat(hw_cid, "Grade 10 Homework", "supergroup", "active")
        self.assertTrue(sheets.set_chat_category(hw_cid, "Homework"))
        self.assertEqual(sheets.get_chat_category(hw_cid), "Homework")

        mod_cfg = sheets.get_chat_mod_settings(hw_cid)
        self.assertTrue(mod_cfg["homework_mode"])
        self.assertFalse(mod_cfg["media_lock"])  # Homework groups allow educational media & PDFs

        fake_bot = MagicMock()
        fake_bot.get_chat_member.return_value = MagicMock(status="member")

        # 1. Clean Homework PDF allowed
        pdf_msg = _make_message(chat_type="supergroup", chat_id=hw_cid, user_id=777401)
        pdf_msg.document = MagicMock(file_name="algebra_homework_ch2.pdf", mime_type="application/pdf", file_id="pdf1")
        ev_pdf = moderation.evaluate_message(fake_bot, pdf_msg)
        self.assertFalse(ev_pdf["violating"])

        # 2. Generate explicit-looking high skin-tone test image -> flagged by $0-cost CV in Homework mode!
        skin_bytes = _make_skin_image_bytes(skin=True)
        skin_dhash, _ = phash.compute_image_hashes(skin_bytes)

        fake_bot.get_file.return_value = MagicMock(file_path="photos/hw_flag.jpg")
        fake_bot.download_file.return_value = skin_bytes

        img_msg = _make_message(chat_type="supergroup", chat_id=hw_cid, user_id=777402, message_id=8810)
        img_msg.photo = [MagicMock(file_id="hw_img_f1", file_size=4000)]

        with patch("lib.moderation.check_image_nsfw_cloud") as mock_cloud:
            ev_img = moderation.evaluate_message(fake_bot, img_msg)
            mock_cloud.assert_not_called()

        self.assertTrue(ev_img["violating"])
        self.assertEqual(ev_img["chat_category"], "Homework")
        self.assertTrue(ev_img["pending_admin_approval"])

        # Enforcement in Homework mode must NOT immediately delete from group — creates Pending report & notifies Admins!
        moderation.enforce_moderation(fake_bot, img_msg, ev_img)
        fake_bot.delete_message.assert_not_called()
        pending_reps = sheets.get_safety_reports(status_filter="Pending")
        self.assertEqual(len(pending_reps), 1)
        rid = pending_reps[0]["Report ID"]
        self.assertEqual(pending_reps[0]["Status"], "Pending")
        fake_bot.send_photo.assert_called()

        # Admin opens Safety Reports tab and taps rep_del:<rid>
        app.bot = fake_bot
        fake_bot.delete_message.reset_mock()
        fake_bot.edit_message_text.reset_mock()

        app.handle_callback(MagicMock(
            id="cb_rep0",
            from_user=_make_user(999001, "Sayar", "Khant", "admin"),
            message=MagicMock(chat=MagicMock(id=999001, type="private"), message_id=950),
            data="adm_reports:0",
        ))
        self.assertIn(rid, fake_bot.edit_message_text.call_args[0][0])

        app.handle_callback(MagicMock(
            id="cb_rdel",
            from_user=_make_user(999001, "Sayar", "Khant", "admin"),
            message=MagicMock(chat=MagicMock(id=999001, type="private"), message_id=950),
            data=f"rep_del:{rid}",
        ))
        fake_bot.delete_message.assert_called_with(hw_cid, 8810)
        resolved = sheets.get_safety_report_by_id(rid)
        self.assertEqual(resolved["Status"], "Removed")
        self.assertIn(skin_dhash, sheets.get_nsfw_phashes())

        # Create a 2nd Homework report and verify Dismiss keeps the message intact
        img_msg2 = _make_message(chat_type="supergroup", chat_id=hw_cid, user_id=777403, message_id=8811)
        img_msg2.photo = [MagicMock(file_id="hw_img_f2", file_size=4000)]
        ev2 = moderation.evaluate_message(fake_bot, img_msg2)
        self.assertIn("0-cost pHash", ev2["media_info"]["reason"])  # Learned immediately!
        moderation.enforce_moderation(fake_bot, img_msg2, ev2)
        fake_bot.delete_message.reset_mock()
        rid2 = sheets.get_safety_reports(status_filter="Pending")[0]["Report ID"]
        app.handle_callback(MagicMock(
            id="cb_rok",
            from_user=_make_user(999001, "Sayar", "Khant", "admin"),
            message=MagicMock(chat=MagicMock(id=999001, type="private"), message_id=951),
            data=f"rep_ok:{rid2}",
        ))
        fake_bot.delete_message.assert_not_called()
        self.assertEqual(sheets.get_safety_report_by_id(rid2)["Status"], "Dismissed")

    def test_telegram_webapp_initdata_auth_and_actions(self):
        from lib import sheets
        from api import webapp as webapp_mod, index as app

        # Seed 1 Confirmed + 1 Pending donation
        sheets.append_donation("G10W01", "Grade 10", "KBZPay", "40000", "40000", "2026-12-26 09:00", "0900", "09123456789", "TXW01", "https://drive.google.com/file/d/driveid000001/view", "Ma Hnin", 888111)
        sheets.confirm_donation(2, "Sayar Khant", "40000")
        sheets.append_donation("G10W02", "Grade 10", "WavePay", "30000", "25000", "2026-12-26 09:15", "0911", "09987654321", "TXW02", "https://drive.google.com/file/d/driveid000002/view", "Ma Hnin", 888111)

        stu_init = self._sign_webapp_init_data({"id": 888111, "first_name": "Ma Hnin", "username": "mahnin"})
        adm_init = self._sign_webapp_init_data({"id": 999001, "first_name": "Sayar", "last_name": "Khant", "username": "sayar"})

        self.assertIsNotNone(webapp_mod.verify_telegram_init_data(stu_init))
        self.assertIsNone(webapp_mod.verify_telegram_init_data(stu_init.replace("mahnin", "hacker")))
        expired_init = self._sign_webapp_init_data({"id": 888111, "first_name": "Ma Hnin"}, auth_date=1000000)
        self.assertIsNone(webapp_mod.verify_telegram_init_data(expired_init))

        class FakeWebAppHandler(webapp_mod.handler):
            def __init__(self, path: str, headers: dict, body: bytes = b""):
                self.path = path
                self.headers = dict(headers)
                self.rfile = io.BytesIO(body)
                if body:
                    self.headers["Content-Length"] = str(len(body))
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        # Unauthenticated API call blocked (403), HTML page loads (200)
        h_html = FakeWebAppHandler("/api/webapp?mode=admin", {})
        h_html.do_GET()
        self.assertEqual(h_html.status_code, 200)
        self.assertIn("School Assistant Mini App", h_html.wfile.getvalue().decode("utf-8"))

        h_unauth = FakeWebAppHandler("/api/webapp?action=bootstrap", {})
        h_unauth.do_GET()
        self.assertEqual(h_unauth.status_code, 403)

        # Student bootstrap gets personal history + QR link + fundraising bars, NOT admin queue
        h_stu = FakeWebAppHandler("/api/webapp?action=bootstrap", {"X-Telegram-Init-Data": stu_init})
        h_stu.do_GET()
        self.assertEqual(h_stu.status_code, 200)
        s_data = json.loads(h_stu.wfile.getvalue().decode("utf-8"))
        self.assertFalse(s_data["viewer"]["is_admin"])
        self.assertEqual(len(s_data["my_donations"]), 2)
        self.assertEqual(s_data["my_summary"]["confirmed_total_ks"], 40000)
        self.assertTrue(any("/api/verify?" in d["verify_url"] for d in s_data["my_donations"]))
        self.assertEqual(s_data["pending_donations"], [])
        self.assertGreater(len(s_data["progress"]["class_bars"]), 0)

        # Student cannot call POST confirm_donation (403)
        h_stu_post = FakeWebAppHandler(
            "/api/webapp",
            {"X-Telegram-Init-Data": stu_init},
            json.dumps({"action": "confirm_donation", "row_num": 3}).encode("utf-8"),
        )
        h_stu_post.do_POST()
        self.assertEqual(h_stu_post.status_code, 403)

        # Admin bootstrap sees Pending queue & Drive ID
        h_adm = FakeWebAppHandler("/api/webapp?action=bootstrap", {"X-Telegram-Init-Data": adm_init})
        h_adm.do_GET()
        a_data = json.loads(h_adm.wfile.getvalue().decode("utf-8"))
        self.assertTrue(a_data["viewer"]["is_admin"])
        self.assertEqual(len(a_data["pending_donations"]), 1)
        self.assertEqual(a_data["pending_donations"][0]["drive_file_id"], "driveid000002")

        # Admin 1-Tap Confirm via Mini App POST with edited amount 35000 triggers QR PDF cert!
        app.bot = MagicMock()
        app.bot.get_chat.return_value = MagicMock(first_name="Ma Hnin", last_name="")
        h_adm_post = FakeWebAppHandler(
            "/api/webapp",
            {"X-Telegram-Init-Data": adm_init},
            json.dumps({"action": "confirm_donation", "row_num": 3, "custom_amount": "35000"}).encode("utf-8"),
        )
        h_adm_post.do_POST()
        self.assertEqual(h_adm_post.status_code, 200)
        p_resp = json.loads(h_adm_post.wfile.getvalue().decode("utf-8"))
        self.assertTrue(p_resp["ok"])
        self.assertEqual(sheets.get_donation_by_row(3)["Status"], "Confirmed")
        self.assertEqual(sheets.get_donation_by_row(3)["Confirmed Amount (Ks)"], "35000")
        app.bot.send_document.assert_called_once()

        # Verify unified api/index.py Vercel router dispatches /api/verify and /api/webapp too
        class FakeUnifiedHandler(app.handler):
            def __init__(self, path: str, headers: dict, body: bytes = b""):
                self.path = path
                self.headers = dict(headers)
                self.rfile = io.BytesIO(body)
                if body:
                    self.headers["Content-Length"] = str(len(body))
                self.wfile = io.BytesIO()
                self.status_code = None

            def send_response(self, code, message=None):
                self.status_code = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        u_ver = FakeUnifiedHandler("/api/verify?sid=G10W01&amt=40000&dt=2026-12-26&tx=TXW01&sig=bad", {})
        u_ver.do_GET()
        self.assertEqual(u_ver.status_code, 400)
        self.assertIn("INVALID OR TAMPERED CERTIFICATE", u_ver.wfile.getvalue().decode("utf-8"))

        u_wa = FakeUnifiedHandler("/api/webapp?action=bootstrap", {"X-Telegram-Init-Data": stu_init})
        u_wa.do_GET()
        self.assertEqual(u_wa.status_code, 200)
        self.assertTrue(json.loads(u_wa.wfile.getvalue().decode("utf-8"))["ok"])

    def test_receipt_reliability_verdicts_and_blurry_phone_photo_manual_queue(self):
        from datetime import datetime, timedelta, timezone
        from lib import vision, sheets, state
        from api import index as app

        mmt = timezone(timedelta(hours=6, minutes=30))
        sent_dt = datetime(2026, 12, 26, 14, 30, 0, tzinfo=mmt)

        # 1. Earlier transaction time & exact amount -> RELIABLE
        rel_ok = vision.assess_receipt_reliability(
            entered_amount="50000",
            extracted={
                "status": "Success",
                "amount": "50000",
                "transaction_id": "KBZ900112233",
                "date_time": "2026-12-26 01:15:00 PM MMT",
                "to_account": "09123456789",
                "found_accounts": ["09123456789"],
                "raw_text": "KBZPay Success 50,000 Ks",
            },
            expected_account="09123456789",
            submitted_dt=sent_dt,
        )
        self.assertTrue(rel_ok["is_reliable"])
        self.assertEqual(rel_ok["status"], "RELIABLE")
        self.assertTrue(rel_ok["amount_ok"])
        self.assertTrue(rel_ok["time_ok"])

        # 2. Wrong amount + future timestamp -> CHECK_MISMATCH naming exact wrong fields
        rel_bad = vision.assess_receipt_reliability(
            entered_amount="50000",
            extracted={
                "status": "Success",
                "amount": "35000",
                "transaction_id": "KBZ900112244",
                "date_time": "2026-12-27 04:00:00 PM MMT",
                "to_account": "09123456789",
                "found_accounts": ["09123456789"],
                "raw_text": "KBZPay Success 35,000 Ks",
            },
            expected_account="09123456789",
            submitted_dt=sent_dt,
        )
        self.assertEqual(rel_bad["status"], "CHECK_MISMATCH")
        joined_issues = " ".join(rel_bad["issues"])
        self.assertIn("ပမာဏ", joined_issues)
        self.assertIn("ငွေလွှဲချိန်", joined_issues)

        # 3. Blurry / shot by another phone -> queues for Finance/Admin manual watch & approval!
        fake_bot = MagicMock()
        fake_bot.get_file.return_value = MagicMock(file_path="photos/blurry_phone.jpg")
        fake_bot.download_file.return_value = b"not-an-image-blurry-stub"
        fake_bot.send_message.side_effect = lambda cid, txt, **kw: MagicMock(message_id=910)
        app.bot = fake_bot

        uid = 777555
        state.set_step(uid, "waiting_screenshot")
        state.update_data(
            uid,
            student_id="G10B007",
            class_name="Grade 10",
            method="KBZPay",
            entered_amount="45000",
            account_name="Sayar Khant",
            account_number="09123456789",
        )
        blurry_msg = _make_message(chat_type="private", chat_id=uid, user_id=uid, first_name="Mg Aye")
        blurry_msg.photo = [MagicMock(file_id="blur_photo_fid_99", file_size=2400)]

        with patch("api.index.extract_payment_info", return_value={
            "payment_type": "unknown",
            "status": "unknown",
            "amount": "",
            "from_account": "",
            "to_account": "",
            "found_accounts": [],
            "transaction_id": "",
            "date_time": "",
            "raw_text": "",
            "error": "OCR blurred / low contrast",
        }), patch("api.index.upload_screenshot", return_value="https://drive.google.com/file/d/blur_drive_1/view"):
            app.handle_photo(blurry_msg)

        # Must NOT lose the submission; saved as Pending + admins notified with photo preview & watch guidance!
        pending = sheets.get_pending_donations()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["Student ID"], "G10B007")
        self.assertIn("မှုန်ဝါး", pending[0]["Amount Match"])
        fake_bot.send_photo.assert_called()
        admin_card_txts = [
            str(c[0][1]) for c in fake_bot.send_message.call_args_list
            if c[0][0] in (999001, 999002)
        ]
        self.assertTrue(
            any("TX ID" in t and "45,000 Ks" in t and "မှုန်ဝါး" in t for t in admin_card_txts),
            admin_card_txts,
        )

    def test_role_based_admin_finance_and_officer_category_management(self):
        from lib import security, sheets, state
        from api import index as app, webapp as webapp_mod

        fake_bot = MagicMock()
        fake_bot.get_chat.return_value = MagicMock(first_name="Officer", last_name="Test", username="officer_u")
        app.bot = fake_bot

        super_uid = 999001
        fin_uid = 444001
        grp_uid = 444002

        # 1. Super Admin adds Finance Officer (444001) & Group Admin (444002) choosing role category first!
        app.handle_callback(MagicMock(
            id="cb_off_list",
            from_user=_make_user(super_uid, "Super", "Admin", "sa"),
            message=MagicMock(chat=MagicMock(id=super_uid, type="private"), message_id=960),
            data="adm_officers",
        ))
        app.handle_callback(MagicMock(
            id="cb_add_off",
            from_user=_make_user(super_uid, "Super", "Admin", "sa"),
            message=MagicMock(chat=MagicMock(id=super_uid, type="private"), message_id=960),
            data="adm_add_officer",
        ))
        role_menu_txt = fake_bot.edit_message_text.call_args[0][0]
        self.assertIn("Finance", role_menu_txt)
        self.assertIn("Super Admin", role_menu_txt)

        # Choose Finance -> enter user ID 444001
        app.handle_callback(MagicMock(
            id="cb_rf",
            from_user=_make_user(super_uid, "Super", "Admin", "sa"),
            message=MagicMock(chat=MagicMock(id=super_uid, type="private"), message_id=960),
            data="off_role:Finance",
        ))
        self.assertEqual(state.get_step(super_uid), "admin_add_officer_id")
        app.handle_text(_make_message(text=str(fin_uid), chat_type="private", chat_id=super_uid, user_id=super_uid))

        # Choose Admin -> forward message from user 444002
        app.handle_callback(MagicMock(
            id="cb_ra",
            from_user=_make_user(super_uid, "Super", "Admin", "sa"),
            message=MagicMock(chat=MagicMock(id=super_uid, type="private"), message_id=961),
            data="off_role:Admin",
        ))
        fwd_msg = _make_message(text="hello", chat_type="private", chat_id=super_uid, user_id=super_uid)
        fwd_msg.forward_from = _make_user(grp_uid, "Daw", "Mya", "grpadmin")
        app.handle_text(fwd_msg)

        # Verify persisted roles & preserved role when syncing profile!
        self.assertEqual(security.get_admin_role(super_uid), "Super Admin")
        self.assertEqual(security.get_admin_role(fin_uid), "Finance")
        self.assertEqual(security.get_admin_role(grp_uid), "Admin")
        app._synced_admin_profiles.discard(fin_uid)
        app._sync_admin_profile_once(_make_user(fin_uid, "U Finance", "", "fin"))
        self.assertEqual(security.get_admin_role(fin_uid), "Finance")

        # Notification isolation: Finance gets finance alerts; Admin gets group alerts; Super Admin gets BOTH!
        fin_recips = security.get_notification_recipients("finance")
        grp_recips = security.get_notification_recipients("groups")
        self.assertIn(fin_uid, fin_recips)
        self.assertIn(super_uid, fin_recips)
        self.assertNotIn(grp_uid, fin_recips)

        self.assertIn(grp_uid, grp_recips)
        self.assertIn(super_uid, grp_recips)
        self.assertNotIn(fin_uid, grp_recips)

        # Streamlined Bot Menus: ONLY necessary TG actions (no Sheet-duplicate Stats/Accounts/Logs/Annual/Sync buttons!)
        sheet_redundant = {"adm_stats", "adm_accounts", "adm_logs", "adm_admin_logs", "adm_annual", "adm_sync_month"}

        # Finance home shows Approve Donations + WebApp + Refresh ONLY
        fin_txt, fin_kb = app._build_admin_home_view(fin_uid)
        fin_cbs = {b.callback_data for row in fin_kb.keyboard for b in row if getattr(b, "callback_data", None)}
        self.assertIn("adm_pending:0", fin_cbs)
        self.assertIn("adm_refresh", fin_cbs)
        self.assertFalse(fin_cbs & sheet_redundant, fin_cbs & sheet_redundant)
        self.assertNotIn("mod_chats", fin_cbs)
        self.assertNotIn("adm_reports:0", fin_cbs)
        self.assertNotIn("adm_officers", fin_cbs)

        # Group Admin home shows Safety Reports + Groups/Broadcast + Refresh ONLY
        grp_txt, grp_kb = app._build_admin_home_view(grp_uid)
        grp_cbs = {b.callback_data for row in grp_kb.keyboard for b in row if getattr(b, "callback_data", None)}
        self.assertIn("mod_chats", grp_cbs)
        self.assertIn("adm_reports:0", grp_cbs)
        self.assertIn("adm_broadcast", grp_cbs)
        self.assertFalse(grp_cbs & sheet_redundant, grp_cbs & sheet_redundant)
        self.assertNotIn("adm_pending:0", grp_cbs)
        self.assertNotIn("adm_officers", grp_cbs)

        # Super Admin sees Approve Donations + Safety Reports + Add Officers + Groups/Broadcast + Refresh ONLY
        _, sa_kb = app._build_admin_home_view(super_uid)
        sa_cbs = {b.callback_data for row in sa_kb.keyboard for b in row if getattr(b, "callback_data", None)}
        self.assertIn("adm_pending:0", sa_cbs)
        self.assertIn("adm_reports:0", sa_cbs)
        self.assertIn("mod_chats", sa_cbs)
        self.assertIn("adm_officers", sa_cbs)
        self.assertFalse(sa_cbs & sheet_redundant, sa_cbs & sheet_redundant)

        # Mini App bootstrap & action RBAC
        sheets.append_donation("G10R01", "Grade 10", "KBZPay", "20000", "20000", "2026-12-26 10:00", "0900", "09123456789", "TXR01", "https://drive.google.com/file/d/rbacid000001/view", "stu", 888900)
        rid = sheets.create_safety_report(-100777888999, "HW Group", "Homework", 888900, "stu", 77, "photo", "fid77", "0" * 16, "0-cost flag")

        fin_boot = webapp_mod.build_bootstrap_payload({"user_id": fin_uid, "user": {"first_name": "Fin"}})
        self.assertEqual(fin_boot["viewer"]["role"], "Finance")
        self.assertTrue(fin_boot["viewer"]["can_finance"])
        self.assertFalse(fin_boot["viewer"]["can_groups"])
        self.assertEqual(len(fin_boot["pending_donations"]), 1)
        self.assertEqual(fin_boot["safety_reports"], [])
        st_fin_rep, _ = webapp_mod.handle_webapp_action(
            {"user_id": fin_uid, "user": {"first_name": "Fin"}},
            {"action": "delete_report_media", "report_id": rid},
        )
        self.assertEqual(st_fin_rep, 403)

        grp_boot = webapp_mod.build_bootstrap_payload({"user_id": grp_uid, "user": {"first_name": "Grp"}})
        self.assertEqual(grp_boot["viewer"]["role"], "Admin")
        self.assertFalse(grp_boot["viewer"]["can_finance"])
        self.assertTrue(grp_boot["viewer"]["can_groups"])
        self.assertEqual(grp_boot["pending_donations"], [])
        self.assertEqual(len(grp_boot["safety_reports"]), 1)
        st_grp_fin, _ = webapp_mod.handle_webapp_action(
            {"user_id": grp_uid, "user": {"first_name": "Grp"}},
            {"action": "confirm_donation", "row_num": 2},
        )
        self.assertEqual(st_grp_fin, 403)

        # Deactivating officer revokes access cleanly
        app.handle_callback(MagicMock(
            id="cb_odel",
            from_user=_make_user(super_uid, "Super", "Admin", "sa"),
            message=MagicMock(chat=MagicMock(id=super_uid, type="private"), message_id=962),
            data=f"off_del:{grp_uid}",
        ))
        self.assertIsNone(security.get_admin_role(grp_uid))
        self.assertFalse(security.can_manage_groups(grp_uid))

    def test_students_tab_certificate_records_and_polite_welcome(self):
        from lib import messages as MSG, sheets, state
        from api import index as app, verify as verify_mod, webapp as webapp_mod

        # 1. Polite detailed Burmese welcome includes school name, monthly explanation, steps & no barred chart emoji
        self.assertIn("Yesagyo Federal High School (Online)", MSG.DEFAULT_WELCOME)
        self.assertIn("လစဉ်", MSG.DEFAULT_WELCOME)
        self.assertIn("စတင်လှူဒါန်းမည်", MSG.DEFAULT_WELCOME)
        self.assertNotIn("အခြား ဝန်ဆောင်မှုများ", MSG.DEFAULT_WELCOME)
        self.assertNotIn("📊", MSG.DEFAULT_WELCOME)

        # Ensure _send_welcome sends with parse_mode='HTML' and inline student buttons
        fake_bot = MagicMock()
        app.bot = fake_bot
        stu_uid = 888444
        app._send_welcome(fake_bot, stu_uid, stu_uid, "mg_kyaw")
        self.assertEqual(fake_bot.send_message.call_args_list[-1][1].get("parse_mode"), "HTML")

        # 2. Donate, confirm via admin, and re-download custom cert -> updates BOTH Students & Certificate Records tabs
        sheets.append_donation(
            "G10S99", "Grade 10", "KBZPay", "60000", "60000",
            "2026-12-26 11:00:00 AM MMT", "0900", "09123456789", "TXCERT01",
            "https://drive.google.com/file/d/stucert123456/view", "Mg Kyaw", stu_uid,
        )
        ok, _ = app._confirm_and_issue_certificate(_make_user(999001, "Super", "Admin", "sa"), 2)
        self.assertTrue(ok)
        app._send_certificate_for_user(stu_uid, _make_user(stu_uid, "Mg", "Kyaw", "mg_kyaw"), custom_name="Kyaw Zin Htet")

        certs = sheets.get_certificates_by_user(stu_uid)
        self.assertEqual(len(certs), 2)
        self.assertEqual(certs[0]["Recipient Name"], "Kyaw Zin Htet")
        self.assertEqual(certs[1]["Issuance Type"], "Auto (Admin Confirmed)")

        # Students sheet aggregates Student ID, Total Confirmed, and Certificates Issued cleanly
        stu_recs = sheets._table_records(sheets.get_sheet("Students"), "Student ID", sheets._STUDENTS_HEADERS)
        g10_row = next((r for r in stu_recs if r.get("Student ID") == "G10S99"), None)
        self.assertIsNotNone(g10_row)
        self.assertEqual(g10_row["Total Confirmed (Ks)"], "60000")
        self.assertEqual(g10_row["Certificates Issued"], "2")

        # Mini App bootstrap returns my_certificates & student Certificate Records HTML tab
        boot = webapp_mod.build_bootstrap_payload({"user_id": stu_uid, "user": {"first_name": "Mg Kyaw"}})
        self.assertEqual(boot["my_summary"]["certificates_count"], 2)
        self.assertEqual(len(boot["my_certificates"]), 2)
        self.assertIn("Certificate Records", webapp_mod.render_webapp_html())

        # QR Verification portal recognizes recorded Certificate ID
        latest_url = certs[0]["Verify URL"].replace("https://donate-for-school.vercel.app", "")
        from urllib.parse import parse_qs, urlparse
        qs = parse_qs(urlparse(latest_url).query)
        st, html_body = verify_mod.render_verify_html(qs)
        self.assertEqual(st, 200)
        self.assertIn(certs[0]["Certificate ID"], html_body)

        # setup_sheets decorates both new tabs cleanly
        setup_res = sheets.setup_sheets()
        self.assertIn("Students", setup_res["decorated"])
        self.assertIn("Certificate Records", setup_res["decorated"])


if __name__ == "__main__":
    unittest.main()

"""
api/seed.py — Populate Google Sheets with real payment account data.

Payment Accounts layout: ONE ROW PER CLASS
  Class | KBZ Name | KBZ Number | Wave Name | Wave Number | NUG Name | NUG Number | Active

Access:
  GET /api/seed          — skip if data exists
  GET /api/seed?force=1  — clear and re-add
"""
import json
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from lib import sheets

CLASSES = [
    "Grade 6", "Grade 7", "Grade 8",
    "Grade 9", "Grade 10", "Grade 11",
]

ACCOUNTS_HEADER = [
    "Class",
    "KBZ Name", "KBZ Number",
    "Wave Name", "Wave Number",
    "NUG Name",  "NUG Number",
    "Active",
]

SETTINGS_HEADER = ["Key", "Value"]

SETTINGS = [
    ["welcome_message",
     "မင်္ဂလာပါ 🙏✨\n🏫 ကျောင်းထောက်ပံ့ရေး Bot မှ နွေးထွေးစွာ ကြိုဆိုပါသည်။\n\nကျောင်းသား/ကျောင်းသူများ၏ ပညာသင်ကြားရေးအတွက် စေတနာအလျောက် လှူဒါန်းငွေများကို လွယ်ကူစွာ ပေးပို့လှူဒါန်းနိုင်ပါသည်။\n\nစတင်လှူဒါန်းလိုပါက အောက်ပါ ခလုတ်လေးကို နှိပ်ပေးပါနော် 👇"],
    ["thank_you_message",
     "🙏 စေတနာဖြင့် လှူဒါန်းပေးမှုအတွက် ကျေးဇူးအထူးတင်ရှိပါသည်!\n\n📋 လှူဒါန်းမှု မှတ်တမ်း (စိစစ်ဆဲ / Pending)\n─────────────────────\n🎓 Student ID  : {student_id}\n📚 တန်း       : {class_name}\n💳 ငွေလွှဲနည်း  : {method}\n💰 ပမာဏ       : {amount} Ks\n👤 အကောင့်    : {account_name}\n🔢 TX ID       : {transaction_id}\n🕐 ရက်/အချိန်   : {date_time}\n─────────────────────\n⏳ Admin မှ Transaction နှင့် ပမာဏကို စစ်ဆေးအတည်ပြုပေးနေပါသည်။\nအတည်ပြုပြီးသည်နှင့် ဂုဏ်ပြုလက်မှတ် (Certificate) ကို ဤ Bot မှတဆင့် အလိုအလျောက် ပေးပို့ပေးပါမည် 🎓✨"],
]


def build_rows() -> list[list[str]]:
    """One row per class: Class | KBZ Name | KBZ No | Wave Name | Wave No | NUG Name | NUG No | Active"""
    rows = []
    for cls in CLASSES:
        rows.append([
            cls,
            "Daw Aye Aye Myint", "09981059064",       # KBZ
            "Ko Khant",          "09941197735",        # Wave
            "Sayar Khant",       "sayarkhant*nugpay.app",  # NUG
            "TRUE",
        ])
    return rows


def seed_sheets(force: bool = False) -> dict:
    results = {}
    sheets.setup_sheets()

    # ── Payment Accounts ──────────────────────────────────────────
    existing_accounts = sheets.get_all_accounts()
    rows = build_rows()

    if force or not existing_accounts:
        ws_acc = sheets.get_sheet("Payment Accounts")
        ws_acc.clear()
        ws_acc.append_row(ACCOUNTS_HEADER)
        ws_acc.append_rows(rows, value_input_option="USER_ENTERED")
        results["payment_accounts"] = f"Added {len(rows)} rows (1 row per class, 3 methods as columns)"
    else:
        results["payment_accounts"] = f"Already has {len(existing_accounts)} rows — use ?force=1 to reset"

    # ── Settings ──────────────────────────────────────────────────
    existing_settings = sheets.get_settings(force_refresh=True)
    if force or not existing_settings:
        for k, v in SETTINGS:
            sheets.set_setting(k, v)
        results["settings"] = f"Added {len(SETTINGS)} rows"
    else:
        results["settings"] = f"Already has {len(existing_settings)} keys — use ?force=1 to reset"

    sheets.decorate_all_sheets()
    return results


class handler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass

    def _send(self, status: int, body: str):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        force = "1" in qs.get("force", [])
        try:
            results = seed_sheets(force=force)
            self._send(200, json.dumps({"ok": True, "results": results}))
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}))

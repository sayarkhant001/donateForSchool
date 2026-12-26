"""
lib/messages.py — Polite Burmese Unicode strings for the school donation & safety bot.

Static strings are defined here.
Dynamic strings (welcome_message, thank_you_message, etc.) can also be customized
in the Google Sheets "Settings" tab at runtime via sheets.get_settings().
"""

# ─── Static UI Labels (Polite Student-Friendly Burmese) ───────────────────────

NOT_MEMBER = (
    "🙏 အားနာပါသည်ခင်ဗျ/ရှင် — ဤ Bot ကို အသုံးပြုခွင့် မရှိသေးပါ။\n\n"
    "သတ်မှတ်ထားသော ကျောင်း Channel/Group ၏ အဖွဲ့ဝင်များနှင့် Admin များသာ\n"
    "အသုံးပြုနိုင်ပါသည်ခင်ဗျ/ရှင်။"
)


ASK_STUDENT_ID = (
    "🎓 ကျေးဇူးပြု၍ ကျောင်းသား ID ကို ရိုက်ထည့်ပေးပါနော်\n\n"
    "📝 ဥပမာ - g9A-001 သို့မဟုတ် G9A001\n"
    "(စာလုံးအကြီး/အသေးနှင့် dash များ ထည့်သွင်းရိုက်နိုင်ပါသည်)"
)

INVALID_STUDENT_ID = (
    "🙏 ကျောင်းသား ID ပုံစံ မမှန်ကန်သေးပါခင်ဗျ/ရှင်။\n"
    "ကျေးဇူးပြု၍ G9A001 ကဲ့သို့ ပြန်လည်ရိုက်ထည့်ပေးပါနော်။"
)

CHOOSE_CLASS = "📚 ကျေးဇူးပြု၍ တန်း (Grade) ကို ရွေးချယ်ပေးပါနော်"

CHOOSE_METHOD = "💳 ကျေးဇူးပြု၍ ငွေလွှဲနည်းလမ်းကို ရွေးချယ်ပေးပါနော်"

WAVE_LABEL  = "🟨 WavePay"
NUG_LABEL   = "🔷 NUGPay"

NO_ACCOUNT = (
    "🙏 အားနာပါသည် — ဤတန်းအတွက် {} အကောင့် မထည့်သွင်းရသေးပါ။\n"
    "ကျေးဇူးပြု၍ Admin သို့မဟုတ် ဆရာ/ဆရာမထံ ဆက်သွယ်ပေးပါနော်။"
)

SHOW_ACCOUNT_WAVE = (
    "✅ WavePay / KBZPay အကောင့် အချက်အလက်\n\n"
    "👤 အမည်      - {account_name}\n"
    "📱 ဖုန်းနံပါတ် - {account_number}\n\n"
    "အထက်ပါ အကောင့်သို့ ငွေလွှဲပေးပြီးနောက် ဆက်လက်လုပ်ဆောင်ပေးပါနော် 🙏"
)

SHOW_ACCOUNT_NUG = (
    "🔷 NUGPay အကောင့် အချက်အလက်\n\n"
    "👤 အမည်  - {account_name}\n"
    "🔑 NUG ID - {account_number}\n\n"
    "အထက်ပါ အကောင့်သို့ ငွေလွှဲပေးပြီးနောက် ဆက်လက်လုပ်ဆောင်ပေးပါနော် 🙏"
)

ASK_AMOUNT = (
    "💰 ကျေးဇူးပြု၍ လှူဒါန်းလိုသော ပမာဏကို ကျပ် (Ks) ဖြင့် ဂဏန်းသာ ရိုက်ထည့်ပေးပါနော်\n\n"
    "📝 ဥပမာ - 5000"
)

INVALID_AMOUNT = (
    "🙏 ပမာဏ မှားယွင်းနေပါသဖြင့် ဂဏန်းသက်သက်သာ ပြန်လည်ရိုက်ထည့်ပေးပါနော် (ဥပမာ - 5000)"
)

ASK_SCREENSHOT = (
    "📸 ကျေးဇူးပြု၍ ငွေလွှဲပြီးစီးကြောင်း Transaction Screenshot (၁ ပုံ) ကို ပေးပို့ပေးပါနော် 🙏\n\n"
    "⚠️ ရှင်းလင်းသော Screenshot တစ်ပုံသာ ပေးပို့ပေးရန် မေတ္တာရပ်ခံပါသည်။"
)

PROCESSING = "⏳ Screenshot ကို စစ်ဆေးပေးနေပါသည်... ခေတ္တစောင့်ဆိုင်းပေးပါနော် 🙏"

EXTRACTION_FAILED = (
    "🙏 Screenshot မှ အချက်အလက် ဖတ်ရှုမရသေးပါခင်ဗျ/ရှင်။\n"
    "ကျေးဇူးပြု၍ ပိုမိုရှင်းလင်းသော Screenshot ပုံကို ပြန်လည်ပေးပို့ပေးပါနော်။"
)

NOT_SUCCESS = (
    "🙏 ငွေလွှဲမှု မအောင်မြင်သေးပါ (Status: {status})\n"
    "ကျေးဇူးပြု၍ အောင်မြင်ပြီးစီးသော (Success) Transaction ၏ Screenshot ကိုသာ ပေးပို့ပေးပါနော်။"
)

AMOUNT_NOTE = (
    "📌 မှတ်ချက် - Screenshot ပမာဏနှင့် ရိုက်ထည့်ပမာဏ ကွဲလွဲနေပါသဖြင့်\n"
    "Admin မှ သေချာစွာ စစ်ဆေးအတည်ပြုပေးပါမည် 🙏"
)

DUPLICATE_TX = (
    "🙏 ဤ Transaction ID သည် ယခင်က တင်သွင်းထားပြီး ဖြစ်ပါသည်။\n"
    "ထပ်မံ တင်သွင်း၍ မရနိုင်သေးပါခင်ဗျ/ရှင်။"
)

WRONG_ACCOUNT = (
    "🙏 ငွေလွှဲလက်ခံအကောင့် မကိုက်ညီသေးပါခင်ဗျ/ရှင်\n\n"
    "ငွေလွှဲရမည့် အကောင့် - {expected}\n"
    "Screenshot တွင်     - {found}\n\n"
    "ကျေးဇူးပြု၍ မှန်ကန်သော အကောင့်သို့ ငွေလွှဲပြီး ပြန်လည်ပေးပို့ပေးပါနော်။"
)

RATE_LIMITED = (
    "⏱️ မကြာသေးမီက တင်သွင်းထားပြီး ဖြစ်ပါသည်။\n"
    "ကျေးဇူးပြု၍ {seconds} စက္ကန့် ကြာပြီးမှ ထပ်မံပေးပို့ပေးပါနော် 🙏"
)

CANCEL_MSG = "🙏 လုပ်ဆောင်မှုကို ပယ်ဖျက်လိုက်ပါပြီ။ ပြန်လည်စတင်လိုပါက /start ကို နှိပ်ပေးပါနော် ✨"

# ─── Admin Strings (Burmese) ──────────────────────────────────────────────────

ADMIN_MENU = (
    "👨‍💼 <b>Admin ထိန်းချုပ်ခန်းမ</b>\n\n"
    "အသုံးပြုလိုသော လုပ်ဆောင်ချက်ကို ခလုတ်နှိပ်၍ ရွေးချယ်ပေးပါ 👇"
)

NOT_ADMIN = "🙏 Admin များသာ ဤလုပ်ဆောင်ချက်ကို အသုံးပြုနိုင်ပါသည်ခင်ဗျ/ရှင်။"

BROADCAST_PROMPT = (
    "📢 Broadcast ပေးပို့မည့် သတင်းစကား (စာသား / ဓာတ်ပုံ / ဗီဒီယို / PDF ဖိုင် / အသံဖိုင်) ကို ပေးပို့ပေးပါ 👇\n"
    "(❌ ပယ်ဖျက်မည် ခလုတ်ဖြင့် ရပ်တန့်နိုင်ပါသည်)"
)

BROADCAST_SENT = "✅ သတင်းစကားကို {count} ခုထံ အောင်မြင်စွာ ပေးပို့ပြီးပါပြီ။"

STATS_HEADER = "📑 လှူဒါန်းမှု စာရင်း"

NO_STATS = "📭 မှတ်တမ်း ဒေတာ မရှိသေးပါ။"

CATEGORY_LABELS = {
    "Primary": "🧒 မူလတန်း (Primary)",
    "Middle": "📘 အလယ်တန်း (Middle)",
    "High": "🎓 အထက်တန်း (High)",
    "Schoolwide": "🏫 တစ်ကျောင်းလုံး (Schoolwide)",
    "Teachers": "👩‍🏫 ဆရာ/ဆရာမများ (Teachers)",
    "Homework": "📚 အိမ်စာအုပ်စု (Homework)",
}

# ─── Default fallbacks (if Settings sheet is missing) ─────────────────────────

DEFAULT_WELCOME = (
    "မင်္ဂလာပါ 🙏✨\n"
    "🏫 <b>Yesagyo Federal High School (Online)</b> — ကျောင်းထောက်ပံ့ရေး Bot မှ လှိုက်လှဲနွေးထွေးစွာ ကြိုဆိုပါသည်ခင်ဗျ/ရှင်။\n\n"
    "ကျောင်းသား/ကျောင်းသူများနှင့် မိဘများအနေဖြင့် ကျောင်း၏ ပညာသင်ကြားရေး လုပ်ငန်းစဉ်များ ချောမွေ့စေရန် "
    "<b>လစဉ် ကျောင်းထောက်ပံ့ရေး လှူဒါန်းမှု</b> များကို အချိန်မရွေး၊ စေတနာအလျောက် မည်သည့်ပမာဏမဆို လွယ်ကူစွာ ပေးပို့လှူဒါန်းနိုင်ပါသည် —\n\n"
    "📌 <b>လှူဒါန်းနည်း အဆင့်ဆင့် -</b>\n"
    "1️⃣ အောက်ပါ <b>🚀 စတင်လှူဒါန်းမည်</b> ခလုတ်ကို နှိပ်၍ မိမိ၏ <b>Student ID</b> နှင့် <b>တန်း (Class)</b> ကို ရွေးချယ်ပါ။\n"
    "2️⃣ ပြသထားသော <b>🟦 KBZPay · 🟨 WavePay · 🔷 NUGPay</b> အကောင့်သို့ ငွေလွှဲပေးပါ။\n"
    "3️⃣ လှူဒါန်းငွေပမာဏ (Ks) ရိုက်ထည့်ပြီး Transaction Screenshot (၁ ပုံ) ပေးပို့ပါ။\n"
    "4️⃣ Admin / Finance မှ စစ်ဆေးအတည်ပြုပြီးသည်နှင့် <b>QR Code ပါသော PDF ဂုဏ်ပြုလက်မှတ်</b> ကို ဤ Bot မှ အလိုအလျောက် ပေးပို့ပေးပါမည် 🎓\n\n"
    "💡 <b>အခြား ဝန်ဆောင်မှုများ -</b>\n"
    "• <b>🎓 လက်မှတ် ထုတ်ယူမည်</b> — ဂုဏ်ပြုလက်မှတ် ပြန်လည်ထုတ်ယူရန် (သို့) နာမည်ပြောင်းထုတ်ရန်\n"
    "• <b>📱 မှတ်တမ်း & Progress</b> — မိမိ၏ လှူဒါန်းမှု မှတ်တမ်း၊ လက်မှတ်များ နှင့် ကျောင်း Progress ကြည့်ရန်\n\n"
    "<i>(အချိန်မရွေး ရပ်နားလိုပါက /cancel ကို နှိပ်နိုင်ပါသည် 🙏)</i>\n"
    "👇 စတင်ရန် အောက်ပါ ခလုတ်များကို ရွေးချယ်နှိပ်ပေးပါနော် -"
)

DEFAULT_THANK_YOU = (
    "🙏 စေတနာဖြင့် လှူဒါန်းပေးမှုအတွက် ကျေးဇူးအထူးတင်ရှိပါသည်!\n\n"
    "📋 လှူဒါန်းမှု မှတ်တမ်း (စိစစ်ဆဲ / Pending)\n"
    "─────────────────────\n"
    "🎓 Student ID  : {student_id}\n"
    "📚 တန်း       : {class_name}\n"
    "💳 နည်းလမ်း   : {method}\n"
    "💰 ပမာဏ       : {amount} Ks\n"
    "🏦 အကောင့်    : {account_name}\n"
    "🔢 TX ID      : {transaction_id}\n"
    "📅 ရက်စွဲ     : {date_time}\n"
    "─────────────────────\n"
    "⏳ Admin မှ Transaction နှင့် ပမာဏကို စစ်ဆေးအတည်ပြုပေးနေပါသည်။\n"
    "အတည်ပြုပြီးသည်နှင့် ဂုဏ်ပြုလက်မှတ် (Certificate) ကို ဤ Bot မှတဆင့် အလိုအလျောက် ပေးပို့ပေးပါမည် 🎓✨"
)

PENDING_NOTICE = (
    "⏳ Admin မှ Transaction နှင့် ပမာဏကို စစ်ဆေးအတည်ပြုပြီးသည်နှင့် "
    "ဂုဏ်ပြုလက်မှတ် (Certificate) ကို အလိုအလျောက် ပေးပို့ပေးပါမည် 🙏"
)

START_BUTTON = "🚀 စတင်လှူဒါန်းမည်"
CANCEL_BUTTON = "❌ ပယ်ဖျက်မည်"

# Legacy labels recognized once so cached client under-menus self-clear gracefully
BTN_DONATE = "💰 လှူဒါန်းမည်"
BTN_CERT_MENU = "🎓 လက်မှတ် ထုတ်ယူမည်"
BTN_CANCEL = "❌ ပယ်ဖျက်မည်"
BTN_ADMIN_PANEL = "👨‍💼 Admin Panel"

# ─── Certificate & Approval Notifications ─────────────────────────────────────

CERTIFICATE_CAPTION = (
    "🎓 သင်၏ ဂုဏ်ပြုလက်မှတ် (Donation Certificate)\n\n"
    "စေတနာဖြင့် ကျောင်းထောက်ပံ့ပေးမှုအတွက် ကျေးဇူးအထူးတင်ရှိပါသည် 🙏✨"
)

CERTIFICATE_GENERATING = "⏳ ဂုဏ်ပြုလက်မှတ် ပြုလုပ်ပေးနေပါသည်... ခေတ္တစောင့်ဆိုင်းပေးပါနော် 🙏"

NO_CERTIFICATE = (
    "📭 အတည်ပြုပြီးသော လှူဒါန်းမှု မှတ်တမ်း မတွေ့ရှိသေးပါခင်ဗျ/ရှင်။\n"
    "ဦးစွာ /start နှိပ်ပြီး 🚀 စတင်လှူဒါန်းမည် မှတဆင့် လှူဒါန်းပေးနိုင်ပါသည် 🙏"
)

CERT_PENDING_APPROVAL = (
    "⏳ သင်၏ လှူဒါန်းမှု (ပမာဏ - {amount} Ks | TX - {tx_id}) ကို\n"
    "Admin မှ စစ်ဆေးအတည်ပြုနေဆဲ ဖြစ်ပါသည်။\n\n"
    "အတည်ပြုပြီးသည်နှင့် ဂုဏ်ပြုလက်မှတ် (Certificate) ကို ဤ Bot မှတဆင့် "
    "အလိုအလျောက် ပေးပို့ပေးပါမည် 🙏✨"
)

CERT_REJECTED = (
    "🙏 အားနာပါသည် — သင်၏ နောက်ဆုံးတင်သွင်းမှုကို Admin မှ အတည်မပြုနိုင်သေးပါ။\n"
    "အသေးစိတ်သိရှိလိုပါက Admin ထံ ဆက်သွယ်မေးမြန်းနိုင်ပါသည် "
    "(သို့မဟုတ် /start နှိပ်၍ မှန်ကန်သော Screenshot ဖြင့် ထပ်မံပေးပို့နိုင်ပါသည်)။"
)

CERT_APPROVED_STUDENT = (
    "🎉 ဂုဏ်ယူပါသည်! Admin မှ သင်၏ လှူဒါန်းမှုကို စစ်ဆေးအတည်ပြုပြီးပါပြီ 🙏✨\n\n"
    "🎓 Student ID       : {student_id}\n"
    "📚 တန်း            : {class_name}\n"
    "💳 နည်းလမ်း        : {method}\n"
    "💰 အတည်ပြုပမာဏ   : {amount} Ks\n"
    "🔢 TX ID           : {transaction_id}\n\n"
    "ကျောင်းထောက်ပံ့မှုအတွက် ကျေးဇူးအထူးတင်ရှိပါသည်! "
    "သင်၏ ဂုဏ်ပြုလက်မှတ်ကို အောက်တွင် ပေးပို့ပေးထားပါသည် 👇"
)

DONATION_REJECTED_STUDENT = (
    "🙏 အားနာပါသည် — Admin မှ သင်၏ လှူဒါန်းမှု တင်သွင်းချက် (TX: {transaction_id}, ပမာဏ: {amount} Ks) ကို\n"
    "စစ်ဆေးရာတွင် အတည်မပြုနိုင်သေးပါ။\n\n"
    "အသေးစိတ်သိရှိလိုပါက Admin ထံ ဆက်သွယ်မေးမြန်းနိုင်ပါသည် "
    "(သို့မဟုတ် /start နှိပ်၍ မှန်ကန်သော Screenshot ဖြင့် ထပ်မံပေးပို့နိုင်ပါသည်)။"
)

CERTIFICATE_FAILED = (
    "🙏 အားနာပါသည် — ဂုဏ်ပြုလက်မှတ် ထုတ်လုပ်ရာတွင် အခက်အခဲ ဖြစ်ပွားနေပါသည်။\n"
    "ခေတ္တစောင့်ပြီး ထပ်မံကြိုးစားပေးပါနော်။"
)

CERT_BUTTON = "🎓 လက်မှတ် ထုတ်ယူမည်"
CERT_CUSTOM_NAME_BUTTON = "✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်"
ASK_CERT_NAME = (
    "✏️ ကျေးဇူးပြု၍ လက်မှတ်ပေါ်တွင် ဖော်ပြလိုသော အမည်ကို ရိုက်ထည့်ပေးပါနော်\n"
    "(အင်္ဂလိပ်စာဖြင့် ရိုက်ထည့်ပေးပါက ပိုမိုသေသပ်လှပပါသည် — ဥပမာ: Ma Hnin Wai)\n\n"
    "/cancel နှိပ်၍ ပယ်ဖျက်နိုင်ပါသည်။"
)

# ─── K-12 Moderation Warnings (Bilingual: Burmese + English) ───────────────────

MOD_WARN_LINK = (
    "⛔ {mention} — ကျေးဇူးပြု၍ သတိပြုပေးပါနော် — Admin များသာ Link ပေးပို့ခွင့် ရှိပါသည်။\n"
    "Only admins are permitted to send links in this school chat. [Strike {strikes}]"
)

MOD_WARN_HARASSMENT = (
    "🛡️ {mention} — ကျောင်းပတ်ဝန်းကျင်နှင့် မသင့်လျော်သော စကားလုံး/နှောင့်ယှက်မှုကို ဖယ်ရှားလိုက်ပါသည်။\n"
    "Inappropriate language or harassment is strictly prohibited in this K-12 environment. [Strike {strikes}]"
)

MOD_WARN_NSFW = (
    "🔞 {mention} — မသင့်လျော်သော ပုံ/စာ (NSFW/Nudity) ကို ဖယ်ရှားလိုက်ပါသည်။\n"
    "Explicit or unsafe media/content is strictly prohibited in this K-12 school chat. [Strike {strikes}]"
)

MOD_WARN_MEDIA_LOCK = (
    "🔒 {mention} — ယခုအချိန်တွင် Admin များသာ မီဒီယာ ပေးပို့ခွင့် ရှိပါသည်ခင်ဗျ/ရှင်။\n"
    "Media sharing is currently restricted to admins only."
)

MOD_MUTED_NOTICE = (
    "🔇 {mention} သည် စည်းကမ်းချိုးဖောက်မှုကြောင့် {minutes} မိနစ် စာပို့ခွင့် ယာယီပိတ်သိမ်းခံရပါသည်။\n"
    "User muted for {minutes} minutes due to repeated or severe K-12 policy violations."
)

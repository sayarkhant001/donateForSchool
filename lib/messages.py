"""
lib/messages.py — All Burmese Unicode strings for the DonatingBot.

Static strings are defined here.
Dynamic strings (welcome, thank_you, etc.) are loaded from the
Google Sheets "Settings" tab at runtime via sheets.get_settings().
"""

# ─── Static UI Labels ─────────────────────────────────────────────────────────

NOT_MEMBER = (
    "⛔ ဤ bot ကို အသုံးပြုခွင့် မရှိပါ။\n\n"
    "သတ်မှတ်ထားသော channel ၏ member များသာ\n"
    "ဤ bot ကို အသုံးပြုနိုင်သည်။"
)


ASK_STUDENT_ID = (
    "🎓 ကျောင်းသား ID ကို ရိုက်ထည့်ပါ\n\n"
    "📝 ဥပမာ - g9A-001 သို့မဟုတ် G9A001\n"
    "(စာလုံးကြီး၊ ကြားပြက်ခြားနှင့် dash များ ရိုက်ချရနိုင်သည်)"
)

INVALID_STUDENT_ID = (
    "❌ Student ID မမှန်ကန်ပါ။\n"
    "ဥပမာ - G9A001 ဟု ရိုက်ထည့်ပါ။"
)

CHOOSE_CLASS = "📚 တန်းကို ရွေးချယ်ပါ"

CHOOSE_METHOD = "💳 ငွေလွှဲနည်းလမ်းကို ရွေးချယ်ပါ"

WAVE_LABEL  = "💜 WavePay"
NUG_LABEL   = "🟡 NUGPay"

NO_ACCOUNT = (
    "⚠️ ဤတန်းအတွက် {} အကောင့် မပေးထားသေးပါ။\n"
    "ဆရာ/ဆရာမနှင့် ဆက်သွယ်ပါ။"
)

SHOW_ACCOUNT_WAVE = (
    "✅ WavePay အကောင့် -\n\n"
    "👤 အမည် - {account_name}\n"
    "📱 ဖုန်းနံပါတ် - {account_number}\n\n"
    "အထက်ပါ အကောင့်သို့ ငွေလွှဲပြီးနောက် ဆက်လုပ်ပါ။"
)

SHOW_ACCOUNT_NUG = (
    "✅ NUGPay အကောင့် -\n\n"
    "👤 အမည် - {account_name}\n"
    "🔑 NUG ID - {account_number}\n\n"
    "အထက်ပါ အကောင့်သို့ ငွေလွှဲပြီးနောက် ဆက်လုပ်ပါ။"
)

ASK_AMOUNT = (
    "💰 လှူဒါန်းမည့် ပမာဏကို ကျပ် (Ks) ဖြင့် ရိုက်ထည့်ပါ\n\n"
    "ဥပမာ - 5000"
)

INVALID_AMOUNT = (
    "❌ ပမာဏ မမှန်ကန်ပါ။\n"
    "ဂဏန်း သာ ရိုက်ထည့်ပါ။ ဥပမာ - 5000"
)

ASK_SCREENSHOT = (
    "📸 Transaction Screenshot ပေးပို့ပါ\n\n"
    "⚠️ Screenshot တစ်ပုံသာ ပေးပို့ပါ"
)

PROCESSING = "⏳ Screenshot စစ်ဆေးနေသည်... ခေတ္တစောင့်ပါ"

EXTRACTION_FAILED = (
    "❌ Screenshot မှ ဒေတာ ဖတ်မရပါ။\n"
    "ရှင်းလင်းသောပုံကို ပြန်ပေးပို့ပါ။"
)

NOT_SUCCESS = (
    "❌ Transaction မအောင်မြင်ပါ (Status: {status})\n"
    "အောင်မြင်သော Transaction ၏ Screenshot ကိုသာ ပေးပို့ပါ။"
)

# Amount note shown in confirmation (not a rejection — teacher verifies manually)
AMOUNT_NOTE = (
    "📌 မှတ်ချက် - ကျောင်းသား ၂ ဦးနှင့်အထက် SS တစ်ပုံ မျှဝေနိုင်သည်\n"
    "ဆရာ/ဆရာမ မှ စစ်ဆေးပါမည်"
)

DUPLICATE_TX = (
    "❌ ဤ Transaction ID သည် ယခင်က တင်ထားပြီး ဖြစ်သည်။\n"
    "ထပ်မံ တင်၍မရပါ။"
)

WRONG_ACCOUNT = (
    "❌ ငွေလွှဲ ရမည့် အကောင့် မမှန်ကန်ပါ\n\n"
    "ငွေလွှဲ ရမည့် အကောင့် - {expected}\n"
    "Screenshot တွင် - {found}\n\n"
    "မှန်ကန်သော အကောင့်သို့ ငွေလွှဲပြီး ပြန်ပေးပို့ပါ။"
)

RATE_LIMITED = (
    "⏱️ မကြာမီ တင်ထားပြီး ဖြစ်သည်။\n"
    "{seconds} စက္ကန့် ကြာပြီးနောက် ထပ်မံ တင်နိုင်သည်။"
)

CANCEL_MSG = "❌ ပယ်ဖျက်လိုက်သည်။ /start နှိပ်ပြီး ပြန်စတင်နိုင်သည်။"

# ─── Admin Strings ─────────────────────────────────────────────────────────────

ADMIN_MENU = (
    "👨‍💼 <b>Admin မီနူး</b>\n\n"
    "<b>💰 လှူဒါန်းမှု စီမံခန့်ခွဲမှု</b>\n"
    "/stats — နေ့စဉ်/လစဉ် ဝင်ငွေ စစ်ဆေးမည်\n"
    "/accounts — ငွေလွှဲ အကောင့်များ ကြည့်မည်\n"
    "/broadcast — သတင်းစကားများ ပို့မည်\n\n"
    "<b>🛡️ K-12 ကျောင်း လုံခြုံရေး (Groups & Channels)</b>\n"
    "/mod_status — Group/Channel များနှင့် Bot အခြေအနေ စစ်မည်\n"
    "/mod_settings — လုံခြုံရေး စည်းမျဉ်းများ ဖွင့်/ပိတ် ပြင်မည်\n"
    "/banword &lt;word&gt; — တားမြစ်စကားလုံး ထည့်မည် (EN/MM)\n"
    "/unbanword &lt;word&gt; — တားမြစ်စကားလုံး ဖယ်မည်\n"
    "/banwords — တားမြစ်စကားလုံး စာရင်း ကြည့်မည်\n"
    "/allowword &lt;word&gt; — ခြွင်းချက် (Whitelist) စကားလုံး ထည့်မည်\n"
    "/unallowword &lt;word&gt; — ခြွင်းချက် စကားလုံး ဖယ်မည်\n"
    "/allowwords — ခြွင်းချက် စကားလုံး စာရင်း ကြည့်မည်\n"
    "/mod_logs — ဖျက်သိမ်းခဲ့သည့် မှတ်တမ်းများ ကြည့်မည်\n"
    "/unmute &lt;user_id&gt; — Mute ဖြုတ်ပေးမည်\n"
    "/test_mod &lt;text&gt; — စာသား စစ်ဆေးမှု စမ်းသပ်မည်"
)

NOT_ADMIN = "⛔ Admin သာ ဤ command ကို အသုံးပြုနိုင်သည်။"

BROADCAST_PROMPT = (
    "📢 Broadcast လုပ်မည့် သတင်းစကား ရိုက်ထည့်ပါ\n"
    "(/cancel နှိပ်ပြီး ပယ်ဖျက်နိုင်သည်)"
)

BROADCAST_SENT = "✅ သတင်းစကားကို {count} ဦးထံ ပေးပို့ပြီးပါပြီ။"

STATS_HEADER = "📊 လှူဒါန်းမှု စာရင်း"

NO_STATS = "📭 ဒေတာ မရှိသေးပါ။"

# ─── Default fallbacks (if Settings sheet is missing) ─────────────────────────

DEFAULT_WELCOME = (
    "🏫 ကျောင်းထောက်ပံ့ရေး Bot သို့ ကြိုဆိုပါသည်။\n\n"
    "ဤ Bot မှတဆင့် ကျောင်းသားများ၏ ပညာသင်ကြားရေးအတွက် \n"
    "လှူဒါန်းငွေများ ပေးပို့နိုင်ပါသည်။\n\n"
    "ဆက်လုပ်ရန် အောက်ပါ ခလုတ်ကို နှိပ်ပါ 👇"
)

DEFAULT_THANK_YOU = (
    "🎉 ကျေးဇူးတင်ပါသည်!\n\n"
    "သင်၏ လှူဒါန်းမှုသည် ကျောင်းသားများအတွက် \n"
    "အလွန် အဖိုးတန်ပါသည်။\n\n"
    "📋 လှူဒါန်းမှု အချက်အလက်\n"
    "─────────────────────\n"
    "🎓 Student ID  : {student_id}\n"
    "📚 တန်း       : {class_name}\n"
    "💳 နည်းလမ်း   : {method}\n"
    "💰 ပမာဏ       : {amount} Ks\n"
    "🏦 အကောင့်    : {account_name}\n"
    "🔢 TX ID      : {transaction_id}\n"
    "📅 ရက်စွဲ     : {date_time}\n"
    "─────────────────────\n"
    "✅ မှတ်တမ်းတင်ပြီးပါပြီ"
)

START_BUTTON = "🚀 ဆက်လုပ်ရန်"
CANCEL_BUTTON = "❌ ပယ်ဖျက်မည်"

# Persistent Bottom Reply Keyboard Buttons (Private DM)
BTN_DONATE = "💰 လှူဒါန်းမည်"
BTN_CERT_MENU = "🎓 လက်မှတ် ထုတ်ယူမည်"
BTN_CANCEL = "❌ ပယ်ဖျက်မည်"
BTN_ADMIN_PANEL = "👨‍💼 Admin Panel"

# ─── Certificate ───────────────────────────────────────────────────────────────

CERTIFICATE_CAPTION = (
    "🎓 သင်၏ လှူဒါန်းမှု လက်မှတ်\n\n"
    "ကျောင်းထောက်ပံ့မှုအတွက် ကျေးဇူးအများကြီး တင်ပါသည် 🙏"
)

CERTIFICATE_GENERATING = "⏳ လက်မှတ် ပြုလုပ်နေသည်..."

NO_CERTIFICATE = (
    "📭 သင်၏ လှူဒါန်းမှု မှတ်တမ်း မတွေ့ပါ။\n"
    "ဦးစွာ 💰 လှူဒါန်းမည် ခလုတ် (သို့) /start နှိပ်ပြီး လှူဒါန်းမှု ပြုလုပ်ပါ။"
)

CERTIFICATE_FAILED = (
    "⚠️ လက်မှတ် ပြုလုပ်မရပါ။\n"
    "ဆက်သွယ်ရေးအခက်အခဲ ရှိနိုင်သည် — နောက်မှ ထပ်ကြိုးစားပါ။"
)

CERT_BUTTON = "🎓 လက်မှတ် ထုတ်ယူမည်"
CERT_CUSTOM_NAME_BUTTON = "✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်"
ASK_CERT_NAME = (
    "✏️ လက်မှတ်ပေါ်တွင် ဖော်ပြလိုသော အမည်ကို ရိုက်ထည့်ပါ\n"
    "(အင်္ဂလိပ်စာဖြင့် ရိုက်ထည့်ပါက ပိုမိုသေသပ်လှပပါသည် — ဥပမာ: Ma Hnin Wai)\n\n"
    "/cancel နှိပ်၍ ပယ်ဖျက်နိုင်သည်။"
)

# ─── K-12 Moderation Warnings (Bilingual: Burmese + English) ───────────────────

MOD_WARN_LINK = (
    "⛔ {mention} — Admin များသာ Link ပေးပို့ခွင့် ရှိပါသည်။\n"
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
    "🔒 {mention} — ယခုအချိန်တွင် Admin များသာ မီဒီယာ ပေးပို့ခွင့် ရှိပါသည်။\n"
    "Media sharing is currently restricted to admins only."
)

MOD_MUTED_NOTICE = (
    "🔇 {mention} သည် စည်းကမ်းချိုးဖောက်မှုကြောင့် {minutes} မိနစ် စာပို့ခွင့် ယာယီပိတ်သိမ်းခံရပါသည်။\n"
    "User muted for {minutes} minutes due to repeated or severe K-12 policy violations."
)

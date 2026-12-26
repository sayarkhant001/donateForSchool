# 🏫 School Assistant & DonatingBot — အပြည့်အစုံ အသုံးပြုနည်း လမ်းညွှန် (မြန်မာဘာသာ)

**Bot Username:** `@khantsschoolassistantbot`  
**Hosting:** Vercel Serverless (`https://donate-for-school.vercel.app`)  
**Database & Storage:** Google Sheets (`botData`) + Google Drive

---

## 📌 မာတိကာ

1. [Bot ၏ အဓိက လုပ်ဆောင်ချက်များ](#၁-bot-၏-အဓိက-လုပ်ဆောင်ချက်များ)
2. [ကျောင်းသား / လှူဒါန်းသူများ အသုံးပြုနည်း](#၂-ကျောင်းသား--လှူဒါန်းသူများ-အသုံးပြုနည်း)
3. [PDF လက်မှတ် (Certificate) ထုတ်ပေးပုံ](#၃-pdf-လက်မှတ်-certificate-ထုတ်ပေးပုံ)
4. [K-12 ကျောင်း Group နှင့် Channel လုံခြုံရေး စနစ်](#၄-k-12-ကျောင်း-group-နှင့်-channel-လုံခြုံရေး-စနစ်)
5. [Group / Channel အုပ်စုခွဲခြင်း (Categories) နှင့် Media Broadcast ပို့နည်း](#၅-group--channel-အုပ်စုခွဲခြင်း-categories-နှင့်-media-broadcast-ပို့နည်း)
6. [ပိတ်ပင်ထားသော စကားလုံးများ (Blocked Keywords) နှင့် စီမံခန့်ခွဲနည်း](#၆-ပိတ်ပင်ထားသော-စကားလုံးများ-blocked-keywords-နှင့်-စီမံခန့်ခွဲနည်း)
7. [Admin ခလုတ်မီနူး (မြန်မာဘာသာ)](#၇-admin-ခလုတ်မီနူး-မြန်မာဘာသာ)
8. [Google Sheets Tab များ ဖွဲ့စည်းပုံ](#၈-google-sheets-tab-များ-ဖွဲ့စည်းပုံ)
9. [Group / Channel အသစ်များ အလွယ်တကူ ထည့်သွင်းနည်း](#၉-group--channel-အသစ်များ-အလွယ်တကူ-ထည့်သွင်းနည်း)

---

## ၁။ Bot ၏ အဓိက လုပ်ဆောင်ချက်များ

ဤ Bot သည် ကျောင်းသား/မိဘများ၏ လှူဒါန်းငွေ စာရင်းသွင်းခြင်း၊ ငွေလွှဲ Screenshot စစ်ဆေးခြင်း၊ PDF ဂုဏ်ပြုလက်မှတ် ထုတ်ပေးခြင်း၊ Bot ပါဝင်သော Group/Channel အားလုံးကို K-12 လုံခြုံရေးစနစ်ဖြင့် အလိုအလျောက် စောင့်ကြည့်ထိန်းသိမ်းခြင်းနှင့် အတန်းအုပ်စုအလိုက် စာသား/မီဒီယာ Broadcast ပေးပို့ခြင်းတို့ကို လုပ်ဆောင်ပေးပါသည်။

---

## ၂။ ကျောင်းသား / လှူဒါန်းသူများ အသုံးပြုနည်း

အောက်ခြေမီနူး (Bottom Under-Menu) မပါဝင်ဘဲ Message များပေါ်ရှိ **Inline ခလုတ်များ** ဖြင့် ယဉ်ကျေးပျူငှာစွာ လမ်းညွှန်ပေးပြီး အလွယ်တကူ အသုံးပြုနိုင်ပါသည် -

1. `/start` နှိပ်ပါ (သတ်မှတ်ထားသော ကျောင်း Channel/Group အဖွဲ့ဝင်များနှင့် Admin များ ခွင့်ပြုသည်)။
2. ကြိုဆိုစာအောက်ရှိ Inline ခလုတ်များမှ ရွေးချယ်ပါ -
   - **🚀 စတင်လှူဒါန်းမည်** — လှူဒါန်းမှု စတင်ရန်
   - **🎓 လက်မှတ် ထုတ်ယူမည်** — Admin အတည်ပြုပြီးသား လှူဒါန်းမှုအတွက် PDF ဂုဏ်ပြုလက်မှတ် ထုတ်ယူရန်
   - _(Admin များအတွက်)_ **👨‍💼 Admin ထိန်းချုပ်ခန်းမ** — Admin မီနူး ဖွင့်ရန်
3. **Student ID** (ဥပမာ `G9A001`) ရိုက်ထည့်ပြီး **တန်း (Grade)** နှင့် **ငွေလွှဲနည်းလမ်း (KBZPay / WavePay / NUGPay)** ခလုတ်ကို ရွေးချယ်ပါ။
4. **ပမာဏ (Ks)** ရိုက်ထည့်ပြီး **Transaction Screenshot (၁ ပုံ)** ပေးပို့ပါ။
5. OCR မှ `Success` ဖြစ်ကြောင်း၊ Transaction ID မထပ်ကြောင်း နှင့် ငွေလွှဲလက်ခံ Account ကိုက်ညီကြောင်း စစ်ဆေးပြီး Google Drive + Google Sheets တွင် **Pending (စိစစ်ဆဲ)** အဖြစ် သိမ်းဆည်းကာ Admin ထံ ချက်ချင်း အကြောင်းကြားပေးမည်။ (လုပ်ဆောင်နေမှုကို ရပ်တန့်လိုပါက `/cancel` နှိပ်နိုင်သည်)။

---

## ၃။ Admin အတည်ပြုခြင်းနှင့် PDF လက်မှတ် (Certificate) ထုတ်ပေးပုံ

- **Admin စစ်ဆေးအတည်ပြုပြီးမှသာ လက်မှတ်ထုတ်ပေးခြင်း:** ကျောင်းသား ပေးပို့သော Screenshot နှင့် ပမာဏကို Admin မှ `/admin` → **⏳ စိစစ်ရန် အလှူများ** Tab တွင် စစ်ဆေး၍ **✅ အတည်ပြုမည်** (သို့) **✏️ ပမာဏပြင် + အတည်ပြု** နှိပ်လိုက်သည်နှင့် ကျောင်းသားထံ ဂုဏ်ပြုလက်မှတ် PDF ကို အလိုအလျောက် ပေးပို့ပေးပါမည်။
- **Pending အခြေအနေ:** Admin မအတည်ပြုသေးမီ `/certificate` (သို့) **🎓 လက်မှတ် ထုတ်ယူမည်** နှိပ်ပါက စိစစ်နေဆဲဖြစ်ကြောင်း ယဉ်ကျေးစွာ အသိပေးပါမည်။
- **အမည်:** `/certificate <Name>` သို့မဟုတ် **✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်** ခလုတ်ဖြင့် စိတ်ကြိုက်အမည် ရိုက်ထည့်နိုင်သည် (မထည့်ပါက Telegram Display Name ကို သုံးသည်)။
- **ပမာဏ:** Admin မှ အတည်ပြုထားသော ပမာဏ (`Confirmed Amount (Ks)` / ကျောင်းသား ရိုက်ထည့်ထားသော ပမာဏ `Entered Amount (Ks)`) ကို ယူ၍ လက်မှတ်ပေါ်တွင် ရိုက်နှိပ်ပေးပါသည်။
- **ရက်စွဲ:** **လက်မှတ် ထုတ်ပေးသည့် အချိန် (Time of Issue)** ၏ မြန်မာစံတော်ချိန် (`MMT UTC+6:30`) ရက်စွဲကို အလိုအလျောက် ပြောင်းလဲ ထည့်သွင်းပေးပါသည်။

---

## ၄။ K-12 ကျောင်း Group နှင့် Channel လုံခြုံရေး စနစ်

Bot ကို Admin အဖြစ် ထည့်သွင်းထားသော Group, Supergroup, Channel အားလုံးတွင် အသေးစိတ် Setting များ လိုက်ပြင်နေစရာမလိုဘဲ အောက်ပါတို့ အလိုအလျောက် အလုပ်လုပ်ပါသည် -

1. **Admin များသာ Link ပို့ခွင့် (Links Admin Only):**
   - Member များ ပို့သော `http/https`, `t.me/...`, `www.`, hidden `text_link`, inline URL button, `[dot]` ရှောင်တိမ်း Link များ၊ Edited Message Link များနှင့် External Channel Spoofing (`sender_chat`) တို့ကို ချက်ချင်း ဖျက်သိမ်းသည်။
2. **မြန်မာ + အင်္ဂလိပ် ဆဲဆို/နှောင့်ယှက်မှု ကာကွယ်ခြင်း (Harassment-Proof):**
   - English, မြန်မာ Unicode, Zawgyi-One နှင့် Romanized Burmese ("Burglish") ဆဲဆို/နှောင့်ယှက်/ခြိမ်းခြောက် စာသားများကို ဖယ်ရှားသည်။
3. **Nude-Proof + Homework PDF/Photo ခွင့်ပြုမှု:**
   - ကျောင်းသားများ အိမ်စာတင်နိုင်ရန် **သန့်ရှင်းသော PDF/Document ဖိုင်များ (`.pdf`, `.docx`, `.pptx`, `.xlsx`, `.txt`) နှင့် အိမ်စာဓာတ်ပုံများကို အလိုအလျောက် ခွင့်ပြုထားပြီး**၊
   - NSFW ဖိုင်အမည် (`nude.pdf` စသည်), Unsafe Sticker Pack, Spoiler Media (`has_media_spoiler`), နှင့် ကိုယ်လုံးတီး/မသင့်လျော်သော ပုံများကိုမူ ချက်ချင်း ဖျက်သိမ်းပြီး Admin ထံ မြန်မာဘာသာဖြင့် သတိပေးချက် ပို့ပေးသည်။
4. **Strike & Auto-Mute:** စည်းကမ်း ၃ ကြိမ် ချိုးဖောက်ပါက (သို့) NSFW Media ပို့ပါက Member ကို မိနစ် ၆၀ ယာယီ Mute လုပ်ပြီး `Moderation Logs` Tab တွင် မှတ်တမ်းတင်သည်။

---

## ၅။ Group / Channel အုပ်စုခွဲခြင်း (Categories) နှင့် Media Broadcast ပို့နည်း

### ၅.၁ အုပ်စု (Category) ၅ မျိုး

Admin Panel မှ Group နှင့် Channel များကို အောက်ပါ အုပ်စု ၅ ခုအဖြစ် အလွယ်တကူ ခွဲခြားသိမ်းဆည်းနိုင်သည် -

1. **🧒 မူလတန်း (Primary)**
2. **📘 အလယ်တန်း (Middle)**
3. **🎓 အထက်တန်း (High)**
4. **🏫 တစ်ကျောင်းလုံး (Schoolwide)**
5. **👩‍🏫 ဆရာ/ဆရာမများ (Teachers)**

_(Group/Channel အသစ် ထည့်လိုက်သည်နှင့် Admin DM သို့ အုပ်စုရွေးချယ်ရန် ခလုတ် ၅ ခု ချက်ချင်း ပေါ်လာပါမည်)_

### ၅.၂ Targeted & Media Broadcast ပေးပို့နည်း

1. `/admin` (သို့) `/start` → **👨‍💼 Admin ထိန်းချုပ်ခန်းမ → 📢 Broadcast ပို့မည်** ခလုတ်ကို နှိပ်ပါ။
2. ပေးပို့လိုသော အုပ်စုကို ရွေးချယ်ပါ -
   - `📢 Group/Channel အားလုံး` | `🧒 မူလတန်း` | `📘 အလယ်တန်း` | `🎓 အထက်တန်း` | `🏫 တစ်ကျောင်းလုံး` | `👩‍🏫 ဆရာ/ဆရာမများ` | `👤 Bot DM သုံးသူများ` | `🌟 အားလုံး`
3. ပေးပို့လိုသော **စာသား (Text)** သို့မဟုတ် **ဓာတ်ပုံ (Photo), ဗီဒီယို (Video), PDF/Document ဖိုင်, အသံဖိုင် (Audio/Voice), GIF** (Caption ပါလျှင် Caption ပါ ပူးတွဲ၍) ပေးပို့လိုက်ရုံဖြင့် ရွေးချယ်ထားသော အုပ်စုထဲရှိ Chat/User အားလုံးထံ တစ်ပြိုင်နက် ပေးပို့ပေးပါမည်။

---

## ၆။ ပိတ်ပင်ထားသော စကားလုံးများ (Blocked Keywords) နှင့် စီမံခန့်ခွဲနည်း

`lib/moderation.py` ထဲတွင် အင်္ဂလိပ်/မြန်မာ Unicode/Zawgyi/Burglish ဆဲဆိုမှု၊ ခြိမ်းခြောက်မှုနှင့် ညစ်ညမ်းစကားလုံးများ Built-in ပါဝင်ပြီး၊ Google Sheets **`Settings`** Tab ထဲတွင် Admin မှ Code ပြင်စရာမလိုဘဲ ထပ်တိုး/ချန်လှပ်နိုင်သည် -

- Key: `mod_banned_words` → ထပ်တိုးပိတ်ပင်လိုသော စကားလုံးများ (Comma `,` ခြားရေးပါ)
- Key: `mod_allowed_words` → ကျောင်းသင်ခန်းစာအတွက် ချန်လှပ်လိုသော Whitelist စကားလုံးများ

---

## ၇။ Admin ခလုတ်မီနူး (မြန်မာဘာသာ)

Private DM တွင် `/admin` ပို့၍ဖြစ်စေ `/start` အောက်ရှိ **👨‍💼 Admin ထိန်းချုပ်ခန်းမ** Inline ခလုတ်ကို နှိပ်၍ဖြစ်စေ ဖွင့်နိုင်သည် -

- **⏳ စိစစ်ရန် အလှူများ** — Pending ဖြစ်နေသော လှူဒါန်းမှုများ၏ Screenshot၊ TX ID နှင့် ပမာဏကို ကြည့်ရှုပြီး **✅ အတည်ပြုမည်** / **✏️ ပမာဏပြင် + အတည်ပြု** / **❌ ငြင်းပယ်မည်** (အတည်ပြုပြီးသည်နှင့် ကျောင်းသားထံ လက်မှတ် အလိုအလျောက် ပို့ပေးသည်)
- **📑 စာရင်းအင်း** — ယနေ့နှင့် ဤလ (MMT) အတည်ပြုပြီး လှူဒါန်းငွေ စာရင်း (🟦 KBZPay / 🟨 WavePay / 🔷 NUGPay အကောင့်တစ်ခုချင်း + Provider Subtotal + Final Total) + Pending စာရင်း
- **🗂️ Admin မှတ်တမ်း** — Admin များ၏ အတည်ပြုခြင်း၊ ငြင်းပယ်ခြင်း၊ Broadcast နှင့် System Sync လုပ်ဆောင်ချက် Audit Logs (Google Sheets `Admin Logs` Tab)
- **💳 ငွေလွှဲအကောင့်များ** — တန်းအလိုက် KBZ/Wave/NUG အကောင့်များ
- **📢 Broadcast ပို့မည်** — အုပ်စုအလိုက် စာသား/မီဒီယာ Broadcast ပို့မည်
- **📂 Group / Channel များ** — စာရင်းသွင်းထားသော Chat များ၏ Category ပြောင်းမည် / စာရင်းမှ ဖယ်မည်
- **➕ Group / Channel ထည့်မည်** — 1-Tap ဖြင့် Group/Channel ထဲ ထည့်မည်
- **📜 စည်းကမ်းမှတ်တမ်း** — နောက်ဆုံး ဖျက်သိမ်း/Mute မှတ်တမ်း ၁၀ ခု
- **📆 Sheets & Charts Sync** — Google Sheet Tab အားလုံးကို Theme၊ Formula နှင့် Graph/Chart များဖြင့် Sync စစ်ဆေးရန်
- **⚡ Refresh (ms)** — Google Sheets ထဲမှ ငွေလွှဲအကောင့်များ (`Payment Accounts`)၊ Settings နှင့် Telegram Command Menu များ (`/start`, `/donate`, `/accounts`, `/refresh` စသည်) ကို Milliseconds အတွင်း ချက်ချင်း Refresh လုပ်ရန် (`/refresh` command ဖြင့်လည်း ခေါ်နိုင်သည်)
- _(Bot ထဲတွင် Payment Method ရွေးချယ်ချိန်၊ `/accounts` ကြည့်ရှုချိန်နှင့် KBZPay/WavePay/NUGPay ရွေးချယ်ချိန်တိုင်း Real Brand Logo များကို တိုက်ရိုက်ပြသပေးပါသည်)_
- **🏆 YYYY Annual** — နှစ်ချုပ် Annual Report Sheet နှင့် Charts ၃ ခု ကြည့်ရှု/Sync လုပ်ရန်
- _(Group ထဲတွင် Mute ဖြုတ်လိုပါက User ၏ စာကို Reply ပြန်၍ `/unmute` ပို့နိုင်သည်)_

---

## ၈။ Google Sheets Tab များ၊ Charts နှင့် နှစ်စဉ်/လစဉ် အလိုအလျောက် စနစ်

1. **`Donations` (Master Start-to-End ၁၈ ကော်လံ A–R):** KPI Summary Block + Payment Method Donut Chart & Bar Chart + Method/Status Color Pills များဖြင့် အလှဆင်ထားသည်။
2. **`Admins` & `Admin Logs`:**
   - **`Admins`:** `Admin User ID`, `Full Name`, `Username`, `Role`, `Status`, `Added At`, `Added By`, `Notes`
   - **`Admin Logs`:** Admin များ၏ လုပ်ဆောင်ချက်အားလုံး (`CONFIRM_DONATION`, `EDIT_CONFIRM_DONATION`, `REJECT_DONATION`, `BROADCAST`, `ADD_CHAT`, `SET_CHAT_CATEGORY`, `REMOVE_CHAT`, `UNMUTE_USER`, `SYNC_SHEETS`, `SYNC_ANNUAL`) ကို အချိန်/Admin/Target/Result နှင့်တကွ Audit Log အဖြစ် မှတ်တမ်းတင်ပေးသည်။
3. **လစဉ် Sheet များ (`YYYY Month`, ဥပမာ `2026 December`, `2027 January`):**
   - **Monthly Summary (Rows 1–8) + Charts ၃ ခု:** `Monthly Total`, `🟦 KBZPay Total`, `🟨 WavePay Total`, `🔷 NUGPay Total`, `Pending Verification`, `Rejected` Formula များနှင့် Donut + Bar Chart များ ပါဝင်သည်။
   - **Isolated Account Breakdown + Provider Subtotals + Final Audit Totals:** KBZPay / WavePay / NUGPay အကောင့်တစ်ခုချင်းစီကို Brand Color Badge (`🟦 K PAY`, `🟨 WAVE`, `🔷 NUG`) နှင့်တကွ သီးခြားခွဲထုတ်ပြီး Account တစ်ခုချင်းစီ၏ စုစုပေါင်း၊ Provider Subtotal (`All KBZPay / All WavePay / All NUGPay`) နှင့် `FINAL GRAND TOTAL` ကို Audit စစ်ဆေးရလွယ်ကူစွာ တွက်ချက်ပေးသည်။
   - **လစဉ် အလိုအလျောက် ဖန်တီးခြင်း (Automation):** Vercel Cron (`/api/cron` — နေ့စဉ် `00:00 MMT`) နှင့် `ensure_current_month_sheet()` မှ လသစ်ရောက်သည်နှင့် Tab အသစ် အလိုအလျောက် ဖန်တီးပေးသည်။
4. **နှစ်စဉ် Annual Report Sheet (`YYYY Annual`, ဥပမာ `2026 Annual`):**
   - **နှစ်စဉ် December 30 ကျော်တိုင်း (Dec 31 00:00 MMT မှစ၍) အလိုအလျောက် ဖန်တီးပေးသည်!**
   - Real KBZPay / WavePay / NUGPay Logo များ၊ ၁၂ လစာ (`January–December`) Breakdown ဇယား၊ တန်းအလိုက် (`Class/Grade`) ဇယားနှင့် **Chart ၃ ခု** (Payment Method Share Donut Chart, 12-Month Stacked Column Chart, Class/Grade Bar Chart) ပါဝင်သည်။
5. **`Payment Accounts` / `Users` / `Monitored Chats` / `Moderation Logs` / `Settings`:** Dashboard Banner + KPI Summary Formula များ + Gridlines ပိတ်ထားသော Clean Card Design + Charts များဖြင့် စနစ်တကျ အလှဆင်ထားသည်။

---

## ၉။ Group / Channel အသစ်များ အလွယ်တကူ ထည့်သွင်းနည်း

1. `/admin` → **➕ Group / Channel ထည့်မည်** ကို နှိပ်ပါ။
2. **➕ Group ထည့်မည် (Admin အလိုအလျောက်)** (သို့) **📢 Channel ထည့်မည် (Admin အလိုအလျောက်)** ကို နှိပ်၍ ကျောင်း Group/Channel ကို ရွေးချယ်ပါ (`Delete Messages` + `Restrict Members` / `Post Messages` ခွင့်ပြုချက်များ အလိုအလျောက် ရွေးချယ်ပြီးသား ဖြစ်သည်)။
3. ထည့်ပြီးသည်နှင့် Admin DM သို့ ပေါ်လာသော ကတ်တွင် အုပ်စု (`မူလတန်း` / `အလယ်တန်း` / `အထက်တန်း` / `တစ်ကျောင်းလုံး` / `ဆရာ/ဆရာမများ`) ကို တစ်ချက်နှိပ် ရွေးချယ်လိုက်ရုံဖြင့် အဆင်သင့် ဖြစ်ပါပြီ။
4. Bot ထည့်ပြီးသား Group/Channel များကိုပါ စာရင်းသွင်းလိုပါက **🔗 ရှိပြီးသား Chat စာရင်းသွင်းမည်** ကို နှိပ်ပြီး Post ၁ ခု Forward လုပ်ခြင်း (သို့) `@username` / `-100...` ID ပို့ခြင်းဖြင့် ချက်ချင်း စာရင်းသွင်းနိုင်သည်။

---

## ၁၀။ International-Level Upgrade များ (အသစ်ထည့်သွင်းထားသော စနစ်များ)

### ၁။ 🔍 QR Code ဂုဏ်ပြုလက်မှတ် စစ်ဆေးရေး စနစ် (`api/verify.py`)
- Admin အတည်ပြုပြီး ထုတ်ပေးသော PDF ဂုဏ်ပြုလက်မှတ်တိုင်း၏ ညာဘက်အောက်ခြေတွင် **HMAC-SHA256 Digital Signature** ပါဝင်သော **QR Code** တစ်ခု အလိုအလျောက် ထည့်သွင်းပေးသည်။
- မည်သူမဆို QR Code ကို Scan ဖတ်လိုက်ရုံဖြင့် `/api/verify` Web Page ပေါ်တွင် ကျောင်းသား ID၊ လှူဒါန်းငွေပမာဏ၊ TX ID၊ ရက်စွဲနှင့် စစ်မှန်ကြောင်း (`Verified Official Certificate`) ကို တိုက်ရိုက် စစ်ဆေးနိုင်ပြီး ပမာဏ/နာမည် ပြင်ဆင်အတုလုပ်ခြင်းကို တားဆီးနိုင်သည်။

### ၂။ 🛡️ Perceptual Image Hashing (`pHash` / `dHash`) + Anti-Edit OCR Check (`lib/phash.py`)
**အလုပ်လုပ်ပုံ အသေးစိတ် -**
1. **SHA256 နှင့် မတူညီပုံ:** ပုံမှန် File Hash (MD5/SHA256) သည် Screenshot ကို 1 Pixel မျှ Crop (ဖြတ်တောက်) လိုက်ရုံ သို့မဟုတ် Messenger/Telegram မှ Re-save လုပ်လိုက်ရုံဖြင့် တန်ဖိုး လုံးဝ ပြောင်းသွားသဖြင့် ပုံဟောင်း ထပ်တင်ခြင်းကို မမိနိုင်ပါ။
2. **64-bit Full + Center-Crop `dHash`:** System သည် ပြေစာပုံကို Grayscale `9×8` Grid နှင့် Center-Crop (အပေါ်/အောက် Status Bar & Nav Bar ဖြတ်ထုတ်ထားသော အလယ် ၇၀% အပိုင်း) `9×8` Grid နှစ်မျိုးလုံးဖြင့် adjacent pixel intensity နှိုင်းယှဉ်၍ 64-bit fingerprint တွက်ချက်သည်။
3. **Hamming Distance စစ်ဆေးခြင်း:** `Receipt Hashes` Google Sheet ထဲရှိ ယခင်ပြေစာများနှင့် Binary bits ကွာဟချက် (`Hamming Distance`) **≤ 8 bits (Full) / ≤ 7 bits (Center-Crop)** အတွင်း တူညီနေပါက TX ID ကို ဖုံးအုပ်/Crop လုပ်၍ ထပ်တင်သော မိတ္တူပုံအဖြစ် ချက်ချင်း ပိတ်ပင်သည်။
4. **EXIF/PNG Editor Signature Detection:** Adobe Photoshop, Canva, PicsArt, GIMP, Snapseed, Pixellab စသည့် Photo Editor Software Metadata Tag များနှင့် 7 ရက်ထက် ဟောင်းနေသော ရက်စွဲ/TX mismatch များကို ဖမ်းယူပြီး Admin စိစစ်ကတ်တွင် **Anti-Edit Flag** သတိပေးချက် ပြသပေးသည်။

### ၃။ 📱 In-Bot Telegram Mini App Dashboard (`api/webapp.py`)
- Bot Welcome Card နှင့် Admin Panel အောက်ရှိ **📱 Dashboard (Mini App)** / **📱 Admin WebApp** ခလုတ်မှတစ်ဆင့် Telegram Inside WebApp ကို တိုက်ရိုက် ဖွင့်နိုင်သည် (`initData` HMAC-SHA256 ဖြင့် လုံခြုံစွာ Sign-In ဝင်သည်)။
- **ကျောင်းသား/မိဘများ:** မိမိ၏ လှူဒါန်းမှု History၊ Status၊ QR Verify Link နှင့် ကျောင်း/တန်းခွဲ Fundraising Progress Bar များကို ကြည့်ရှုနိုင်သည်။
- **Admin များ:** Pending Receipt Screenshot များကို **Zoom ဆွဲကြည့်၍** Entered vs OCR ဘေးချင်းယှဉ် 1-Tap Confirm/Reject လုပ်နိုင်သည့်အပြင် Homework Safety Reports များကို Media Preview + **Approve Delete / Dismiss** တစ်ချက်တည်း ဆောင်ရွက်နိုင်သည်။

### ၄။ ⚡ Ultra-Fast Distributed State — Vercel KV / Upstash Redis (`lib/state.py`)
- Vercel Dashboard တွင် Upstash Redis (`KV_REST_API_URL` / `KV_REST_API_TOKEN` သို့မဟုတ် `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN`) ချိတ်ဆက်ထားပါက User Conversation State နှင့် Atomic Rate Limiting (`SET NX EX`) ကို `< 10 ms` အတွင်း REST API ဖြင့် တိုက်ရိုက် သိမ်းဆည်း/ဖတ်ရှုပေးသည်။ Environment Variables မထည့်ရသေးပါက RAM + Google Sheets `Users` Fallback ဖြင့် အလိုအလျောက် ဆက်လက်အလုပ်လုပ်သည်။

### ၅။ 📚 Homework အုပ်စု $0-Cost Media Guard နှင့် 🚨 Safety Reports စနစ်
- Group Category ထဲတွင် **📚 အိမ်စာအုပ်စု (Homework)** အမျိုးအစား အသစ် ပါဝင်လာပြီး ကျောင်းသားများ PDF နှင့် အိမ်စာဓာတ်ပုံများ ပေးပို့ခွင့် ရှိသည်။
- Homework Group အတွင်းရှိ ပုံ/Sticker များကို API ကုန်ကျစရိတ် **$0** (`mod_nsfw_phashes` Blocklist + Pillow Skin/NSFW Heuristic) ဖြင့် Real-time စစ်ဆေးပြီး မသင့်လျော်ဟု ယူဆပါက **Group ထဲမှ ချက်ချင်း မဖျက်ဘဲ** Google Sheets `Safety Reports` Tab နှင့် Admin DM ထံ Preview ပုံ + **🗑️ အဖွဲ့ထဲမှ ဖျက်မည် / ✅ ပြဿနာမရှိ** ခလုတ်များ ပို့ပေးသည်။ Admin မှ ဖျက်ရန် အတည်ပြုမှသာ Group ထဲမှ ဖျက်ပေးပြီး နောင်အတွက် `pHash` ကို အလိုအလျောက် သင်ယူထားမည် ဖြစ်သည်။
- **🚨 သတင်းပို့ချက်များ (Reports)** Tab မှတစ်ဆင့် Admin များသည် ပွင့်နေသော/စစ်ဆေးပြီးသော Report မှတ်တမ်းအားလုံးကို ကြည့်ရှု စီမံနိုင်သည်။

### ၆။ 🔎 Screenshot ယုံကြည်စိတ်ချရမှု စစ်ဆေးခြင်း နှင့် မှုန်ဝါး/ဖုန်းရိုက်ပုံ Manual Review စနစ်
- Admin နှင့် Finance Officer များထံ Pending Alert ပို့ရာတွင် **Transaction ID**, **Amount (ထည့်ငွေ vs OCR SS)**, **ငွေလွှဲချိန် (SS Time)** နှင့် **ပေးပို့ချိန် (Sent Time)** များကို တစ်နေရာတည်း ရှင်းလင်းစွာ ပြသပေးသည် -
  - `🟢 စိတ်ချရသော ပြေစာ (Reliable)`: ပမာဏ ကိုက်ညီပြီး ငွေလွှဲချိန်သည် SS ပေးပို့ချိန်ထက် စောနေပါက ယုံကြည်စိတ်ချရကြောင်း ပြသသည်။
  - `🟠 ကွဲလွဲချက် တွေ့ရှိ (Manual Check)`: ပမာဏ မကိုက်ညီခြင်း၊ ငွေလွှဲချိန် နောက်ကျ/မှားယွင်းနေခြင်း၊ Editor Tag ပါနေခြင်း သို့မဟုတ် အကောင့်/TX ID မကိုက်ညီပါက **မည်သည့်အချက် မှားယွင်းနေသည်** ကို အတိအကျ ညွှန်ပြ၍ ကိုယ်တိုင်စစ်ဆေးခိုင်းသည်။
  - `📸 မှုန်ဝါးနေသော / အခြားဖုန်းဖြင့် ရိုက်ထားပုံ (Watch & Approve Manually)`: ပုံမှုန်ဝါးနေ၍ Bot မှ မဖတ်နိုင်ပါက ပယ်ချမပစ်ဘဲ Preview ပုံနှင့်တကွ Finance/Super Admin ထံ တိုက်ရိုက်ပေးပို့ပြီး ပုံကြည့်၍ ကိုယ်တိုင် အတည်ပြုနိုင်စေသည်။

### ၇။ 🪪 Role-Based Admin စနစ် (`Super Admin`, `Admin`, `Finance`)
`/admin` → **👥 အရာရှိများ (Add Admin/Finance)** မှတစ်ဆင့် အရာရှိအသစ် ထည့်သွင်းရာတွင် အမျိုးအစား (Role Category) ၃ မျိုး ရွေးချယ်သတ်မှတ်နိုင်သည် -
- **💳 `Finance` (ငွေစာရင်းအရာရှိ):** Pending Donations စိစစ်အတည်ပြုခြင်း၊ စာရင်းအင်း၊ ငွေလွှဲအကောင့်များနှင့် Sheets Sync/Charts ပိုင်းကိုသာ မြင်ရ/လုပ်ဆောင်နိုင်ပြီး Donation Pending Alert များသာ လက်ခံရရှိသည်။
- **🛡️ `Admin` (Group/Channel Admin):** Group/Channel ထည့်သွင်းခြင်း၊ Category သတ်မှတ်ခြင်း၊ Broadcast ပေးပို့ခြင်း၊ စည်းကမ်းထိန်းသိမ်းရေးနှင့် Safety Reports ပိုင်းကိုသာ မြင်ရ/လုပ်ဆောင်နိုင်ပြီး Group/Safety Notification များသာ လက်ခံရရှိသည်။
- **👑 `Super Admin`:** ငွေစာရင်းနှင့် Group/Channel စီမံခန့်ခွဲမှု အားလုံး ဝင်ရောက်စီမံနိုင်ပြီး Officer အသစ် ထည့်/ဖြုတ်နိုင်ကာ Notification အားလုံး လက်ခံရရှိသည်။

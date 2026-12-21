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
5. [ပိတ်ပင်ထားသော စကားလုံးများ (Blocked Keywords) နှင့် Admin မှ ပြင်ဆင်နည်း](#၅-ပိတ်ပင်ထားသော-စကားလုံးများ-blocked-keywords-နှင့်-admin-မှ-ပြင်ဆင်နည်း)
6. [Admin Command များ အပြည့်အစုံ](#၆-admin-command-များ-အပြည့်အစုံ)
7. [Google Sheets Tab များ ဖွဲ့စည်းပုံ](#၇-google-sheets-tab-များ-ဖွဲ့စည်းပုံ)
8. [Group/Channel များတွင် Bot ထည့်သွင်းခြင်းနှင့် Deploy လမ်းညွှန်](#၈-groupchannel-များတွင်-bot-ထည့်သွင်းခြင်းနှင့်-deploy-လမ်းညွှန်)

---

## ၁။ Bot ၏ အဓိက လုပ်ဆောင်ချက်များ

ဤ Bot သည် ကျောင်းသား/မိဘများ၏ လှူဒါန်းငွေ စာရင်းသွင်းခြင်း၊ ငွေလွှဲ Screenshot စစ်ဆေးခြင်း၊ PDF ဂုဏ်ပြုလက်မှတ် ထုတ်ပေးခြင်းနှင့် ကျောင်းသားများ ပါဝင်သော Telegram Group/Channel များကို အန္တရာယ်ကင်းသော K-12 ပတ်ဝန်းကျင် ဖြစ်စေရန် အလိုအလျောက် စောင့်ကြည့်ထိန်းသိမ်းခြင်းတို့ကို တစ်ပြိုင်နက် လုပ်ဆောင်ပေးပါသည်။

- **အဖွဲ့ဝင် စစ်ဆေးမှု (Closed Access):** သတ်မှတ်ထားသော `ALLOWED_CHAT_ID` Channel/Group အဖွဲ့ဝင်များသာ Private DM မှ လှူဒါန်းမှု Flow ကို အသုံးပြုနိုင်သည်။
- **OCR ဖြင့် ငွေလွှဲပြေစာ စစ်ဆေးခြင်း (`lib/vision.py`):** KBZPay, WavePay, NUGPay Screenshot များမှ Status, ပမာဏ, Account နံပါတ်, Transaction ID, ရက်စွဲ/အချိန်တို့ကို အလိုအလျောက် ဖတ်ရှုစစ်ဆေးသည်။
- **Google Drive & Google Sheets မှတ်တမ်း (`lib/drive.py`, `lib/sheets.py`):** Screenshot များကို လအလိုက် Google Drive ဖိုဒါ (`2026 December` စသည်) ထဲသို့ သိမ်းဆည်းပြီး Google Sheets `Donations` Tab တွင် ၁၄ ကော်လံ အပြည့်အစုံ သိမ်းဆည်းသည်။
- **PDF ဂုဏ်ပြုလက်မှတ် (`lib/cert.py`):** လှူဒါန်းသူ၏ အမည်၊ ပမာဏနှင့် ထုတ်ပေးသည့် ရက်စွဲတို့ကို Template ပေါ်တွင် အလိုအလျောက် ထည့်သွင်းပြီး PDF ဖိုင်အဖြစ် ပေးပို့သည်။
- **K-12 ကျောင်း လုံခြုံရေး (`lib/moderation.py`):** Bot ပါဝင်နေသော Group, Supergroup, Channel အားလုံးတွင် Link ကန့်သတ်မှု၊ မြန်မာ/အင်္ဂလိပ် ဆဲဆိုနှောင့်ယှက်မှု ကာကွယ်ရေးနှင့် Nude/NSFW ပုံစစ်ဆေးမှုများကို အချိန်နှင့်တပြေးညီ လုပ်ဆောင်သည်။

---

## ၂။ ကျောင်းသား / လှူဒါန်းသူများ အသုံးပြုနည်း (ခလုတ်များဖြင့် အသုံးပြုနည်း)

Command များ ရိုက်နေစရာမလိုဘဲ Bot ၏ Private Chat (DM) အောက်ခြေတွင် **အမြဲတမ်း ခလုတ်မီနူး (Bottom Buttons)** ပေါ်နေပါမည် -
- **💰 လှူဒါန်းမည်** — လှူဒါန်းမှု စတင်ရန်
- **🎓 လက်မှတ် ထုတ်ယူမည်** — PDF ဂုဏ်ပြုလက်မှတ် ထုတ်ယူရန်
- **❌ ပယ်ဖျက်မည်** — လက်ရှိလုပ်ဆောင်နေမှုကို ရပ်တန့်ရန်
- *(Admin များအတွက် **👨‍💼 Admin Panel** ခလုတ်ပါ တစ်ပါတည်း ပါရှိပါသည်)*

1. **💰 လှူဒါန်းမည် ခလုတ် (သို့) `/start` နှိပ်ပါ**
   - သင်သည် `ALLOWED_CHAT_ID` Channel/Group ၏ အဖွဲ့ဝင် ဖြစ်ပါက ကြိုဆိုစာနှင့် **🚀 ဆက်လုပ်ရန်** ခလုတ် ပေါ်လာမည်။
2. **Student ID ရိုက်ထည့်ပါ**
   - ဥပမာ `g9A-001` သို့မဟုတ် `G9A001` (Bot မှ အလိုအလျောက် စာလုံးကြီး `G9A001` အဖြစ် ပြောင်းလဲပေးသည်)။
3. **တန်း (Class / Grade) ခလုတ် ရွေးချယ်ပါ**
   - `Payment Accounts` Sheet ထဲမှ အတန်းခလုတ်များ (ဥပမာ Grade 6 – Grade 11) ပေါ်လာမည်။
4. **ငွေလွှဲနည်းလမ်း (KBZPay / WavePay / NUGPay) ခလုတ် ရွေးချယ်ပါ**
   - ရွေးချယ်လိုက်သော အတန်းအတွက် Active ဖြစ်နေသော ငွေလွှဲအကောင့်အမည်နှင့် ဖုန်းနံပါတ် / NUG ID ကို ပြသပေးမည်။
5. **လှူဒါန်းမည့် ပမာဏ ရိုက်ထည့်ပါ**
   - ဂဏန်းသက်သက် (ဥပမာ `50000`) ရိုက်ထည့်ပါ။
6. **Transaction Screenshot (၁ ပုံ) ပေးပို့ပါ**
   - Bot မှ OCR ဖြင့် အောက်ပါတို့ကို စစ်ဆေးပါမည် -
     - Status သည် `Success` / `Complete` ဖြစ်ရမည်။
     - **Transaction ID ထပ်မနေစေရ:** တူညီသော Student ID အတွက် TX ID တစ်ခုတည်းကို နှစ်ခါတင်၍မရပါ။ *(ကျောင်းသား ၂ ဦးအတွက် SS တစ်ပုံတည်း မျှဝေသုံးစွဲပါက Student ID မတူသဖြင့် ခွင့်ပြုထားပြီး `AMOUNT_NOTE` ဖြင့် မှတ်ချက်ပြပေးသည်)*
     - ငွေလွှဲလက်ခံမည့် Account (`To Account`) ကိုက်ညီမှု ရှိ/မရှိ စစ်ဆေးသည်။
   - အောင်မြင်ပါက Screenshot ကို Drive သို့တင်၍ Sheets တွင် မှတ်တမ်းသွင်းပြီး ကျေးဇူးတင်စာနှင့်အတူ **🎓 လက်မှတ် ထုတ်ယူမည်** / **✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်** ခလုတ်များ ပို့ပေးပါမည်။
7. **အချိန်မရွေး ရပ်တန့်ရန်:** **❌ ပယ်ဖျက်မည်** ခလုတ်ကို နှိပ်နိုင်သည်။

---

## ၃။ PDF လက်မှတ် (Certificate) ထုတ်ပေးပုံ

လှူဒါန်းမှု ပြီးဆုံးပြီးနောက် ခလုတ်နှိပ်၍ဖြစ်စေ၊ Private DM တွင် `/certificate` (သို့မဟုတ် `/cert`) ရိုက်၍ဖြစ်စေ PDF လက်မှတ်ကို ထုတ်ယူနိုင်ပါသည်။

- **အမည် (Name):**
  - `/certificate Ma Hnin Wai` ကဲ့သို့ အမည်တွဲရိုက်ပါက ထိုအမည်ကို သုံးသည်။
  - **✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်** ခလုတ်ကို နှိပ်ပြီးလည်း နှစ်သက်ရာအမည် ရိုက်ထည့်နိုင်သည်။
  - အမည်သီးသန့် မထည့်ပါက Telegram Profile အမည် (`First Name + Last Name`) ကို သုံးသည်။ (Emoji များပါဝင်ပါက အလိုအလျောက် ဖယ်ရှားပေးပြီး အင်္ဂလိပ်စာလုံး မရှိပါက `Student ID` ကို Fallback အဖြစ် သုံးသည်)။
- **ပမာဏ (Amount):**
  - Screenshot ပေါ်မှ ပမာဏ (`SS Amount`) နှင့် ကျောင်းသား ရိုက်ထည့်သော ပမာဏ (`Entered Amount`) မတူညီသည့်အခါ (ဥပမာ - ညီအစ်ကိုမောင်နှမ ၂ ဦး ပေါင်းလွှဲသည့် Screenshot မျိုး) **ကျောင်းသား ရိုက်ထည့်ထားသော ပမာဏ (`Entered Amount (Ks)`) ကိုသာ ဦးစားပေး ယူ၍** လက်မှတ်ပေါ်တွင် ရိုက်နှိပ်ပေးပါသည်။ (`Entered Amount` ဗလာဖြစ်နေမှသာ `SS Amount` ကို ယူသည်)။
- **ရက်စွဲ (Date):**
  - **လက်မှတ် ထုတ်ပေးသည့် အချိန် (Time of Issue)** ၏ မြန်မာစံတော်ချိန် (`MMT UTC+6:30`) ရက်စွဲကို အလိုအလျောက် ပြောင်းလဲ ရိုက်နှိပ်ပေးပါသည် (ဥပမာ - `21st  December, 2026`)။
- **ဒီဇိုင်းနေရာချထားမှု (`Monthly Donor Certi/25.png`):**
  - အမည် — စာရွက်အလယ် နေရာလွတ် (`y=2168`) တွင် အလိုအလျောက် စာလုံးအရွယ်အစား ချိန်ညှိပေးသည်။
  - ပမာဏ — `for donating " ___ MMK "` ကွက်လပ် (`x=1965..2486`, `y=2654`) ထဲတွင် လိမ္မော်ရောင်ဖြင့် ကွက်တိ ချိန်ညှိပေးသည်။
  - ရက်စွဲ — အောက်ခြေအလယ် (`y=4025`) တွင် အနီရောင်ဖြင့် ထည့်သွင်းပေးသည်။

---

## ၄။ K-12 ကျောင်း Group နှင့် Channel လုံခြုံရေး စနစ်

Bot ကို မည်သည့် Group, Supergroup, Channel တွင်မဆို **Admin** အဖြစ် ထည့်သွင်းထားရုံဖြင့် အောက်ပါ အကာအကွယ်များ အလိုအလျောက် အလုပ်လုပ်ပါသည် (Edited Message များနှင့် Channel Post များကိုပါ စစ်ဆေးသည်)။

### ၄.၁ Link ပေးပို့မှု ကန့်သတ်ခြင်း (Admins Only)
- **Admin များသာ Link ပေးပို့ခွင့်ရှိသည်** (Group Admin/Creator, `ADMIN_IDS`, Anonymous Admin, Official Linked Channel Auto-forward, Channel Post များ ခွင့်ပြုသည်)။
- **အခြား Member များ Link ပို့ပါက ချက်ချင်း ဖျက်သိမ်းသည် -**
  - `https://`, `http://`, `t.me/...`, `www....`, Domain Link များ (`example.com`, `bit.ly/...` စသည်)
  - စာသားနောက်ကွယ်တွင် ဝှက်ထားသော Hyperlink (`text_link`) များနှင့် Inline URL Button များ
  - ရှောင်တိမ်းရေးသားထားသော Link များ (`badsite [dot] com`, `(dot)`, `h t t p s : / /`, Zero-width character ခံထားသော Link များ)
  - Photo/Video Caption, Quoted Text, Poll မေးခွန်း/ရွေးချယ်စရာများထဲမှ Link များ
  - **အပြင် Channel အမည်ခံပြီး Group ထဲ စာပို့ခြင်း (`sender_chat` spoofing)** ကိုပါ ပိတ်ပင်ပြီး `ban_chat_sender_chat` ဖြင့် တားဆီးသည်။
  - *(မှတ်ချက်: `5.000`, `1.5`, `v2.1` ကဲ့သို့ သာမန် ဂဏန်း/ဒသမများကို Link အဖြစ် မှားမဖမ်းပါ)*

### ၄.၂ မြန်မာ + အင်္ဂလိပ် ဆဲဆို/နှောင့်ယှက်မှု ကာကွယ်ခြင်း (Harassment-Proof)
- **အင်္ဂလိပ်ဘာသာ (English):** ဆဲဆိုမှု၊ လိင်ပိုင်းဆိုင်ရာ နှောင့်ယှက်မှု၊ အနိုင်ကျင့်ခြိမ်းခြောက်မှု၊ ကိုယ့်ကိုယ်ကိုယ် အန္တရာယ်ပြုရန် တိုက်တွန်းမှု (`kys`, `kill yourself` စသည်)။
- **ရှောင်တိမ်းရေးသားမှု စစ်ဆေးခြင်း:** `f**k`, `f u c k`, `f4ck`, `p0rn`, Cyrillic/Greek စာလုံးတု (`рorn`, `fuсk`) နှင့် Invisible Unicode များကို ဖမ်းယူသည်။
- **မြန်မာ Unicode + Zawgyi + Burglish:**
  - မြန်မာ Unicode ညစ်ညမ်း/ဆဲဆို/ခြိမ်းခြောက် စကားလုံးများ
  - Zawgyi-One ဖြင့် ရိုက်ထည့်ထားသော စကားလုံးများ (`_normalize_zawgyi_to_unicode`)
  - အင်္ဂလိပ်အက္ခရာဖြင့် ရေးသော မြန်မာဆဲဆိုစကား (`ma aye loe`, `sauk pat`, `khway ma thar` စသည်)
- **False Positive ကာကွယ်မှု:** ကျောင်းသုံးစကားလုံးများ (`class`, `assignment`, `assessment`, `Lee`, `နွားနို့`, `ရေစောက်နက်`, `လိင်ခွဲခြားမှု` စသည်) ကို မှားယွင်း ဖျက်သိမ်းခြင်း မရှိစေရန် Word-Boundary နှင့် Compound Pattern များဖြင့် စစ်ဆေးသည်။

### ၄.၃ Nude-Proof (မသင့်လျော်သော ပုံ/မီဒီယာ ကာကွယ်ခြင်း)
Photo, Video (Thumbnail), GIF/Animation, Video Note, Sticker, Document များကို စစ်ဆေးသည် -
1. **Filename / Sticker Pack / Spoiler စစ်ဆေးမှု:** `nude`, `porn`, `nsfw`, `hentai`, `xxx`, `18+`, `အပြာ`, `ညစ်ညမ်း` စသည့် ဖိုင်အမည်/Sticker Pack အမည်များနှင့် Member များ ပို့သော Blur Spoiler Media (`has_media_spoiler`) များကို ပိတ်ပင်သည်။
2. **Cloud AI Vision (Optional — API Key ထည့်ထားပါက):** `SIGHTENGINE_API_USER`/`SECRET`, `OPENAI_API_KEY`, သို့မဟုတ် AI Studio `GEMINI_API_KEY` (`AIza...`) ထည့်သွင်းထားပါက AI ဖြင့် တိုက်ရိုက်စစ်ဆေးသည်။
3. **Built-in Pillow Skin-Exposure Analyzer:** Cloud API မရှိသည့်အခါ ဓာတ်ပုံ/Thumbnail များ၏ YCbCr + HSV Skin-tone ရာခိုင်နှုန်း၊ အလယ်ဗဟို ဧရိယာ (`center_skin_ratio`) နှင့် 4×4 Block သိပ်သည်းမှုကို တွက်ချက်စစ်ဆေးသည်။ *(ငွေလွှဲပြေစာ/စာရွက်စာတမ်း ပုံဖြူများကို `is_document_like` ဖြင့် ချန်လှပ်ပေးသည်)*
4. **Strict Media Lock vs. Homework Group စီမံခန့်ခွဲပုံ (တစ်ချက်နှိပ် Preset ၃ မျိုး):**
   **👨‍💼 Admin Panel → 🛡️ ကျောင်းလုံခြုံရေး (Groups & Channels)** ထဲမှ Group တစ်ခုချင်းစီအတွက် အောက်ပါ Mode ၃ မျိုးကို ခလုတ်တစ်ချက်နှိပ်ရုံဖြင့် ပြောင်းလဲနိုင်သည် -
   - **🛡️ Standard (`standard`):** ပုံမှန် K-12 Group (Links=AdminOnly, Harassment+NudeProof=ON, Clean Media=Allowed)
   - **📚 Homework (`homework` — အိမ်စာ Group များအတွက်):**
     - ကျောင်းသားများ **PDF ဖိုင်များ (`.pdf`, `.docx`, `.pptx`, `.xlsx`, `.txt`) နှင့် အိမ်စာဓာတ်ပုံများ** ပေးပို့ခွင့် ရှိသည်။ *(စားပွဲ/စာရွက်အလင်းကြောင့် Homework ဓာတ်ပုံများ False-positive မဖြစ်စေရန် ချိန်ညှိထားသည်)*
     - သို့သော် **Link ပို့ခြင်း (Admin-only), မြန်မာ/အင်္ဂလိပ် ဆဲဆိုနှောင့်ယှက်ခြင်း, NSFW ဖိုင်အမည် (`nude.pdf` စသည်) နှင့် ကိုယ်လုံးတီးပုံများကိုမူ ဆက်လက်ပိတ်ပင်ဖျက်သိမ်းပေးသည်**။
     - *(သတိပြုရန်: Telegram Group Settings → Permissions ထဲတွင်လည်း Members များအတွက် `Send Media (Photos & Files)` ကို ဖွင့်ထားပေးရန် လိုအပ်သည်)*
   - **🔒 Lockdown (`lockdown` — စာသားသက်သက် Group များအတွက်):** Member များ ပုံ/Video/Sticker/File လုံးဝ ပို့ခွင့်မရှိဘဲ စာသားသက်သက်သာ ပို့နိုင်သည်။

### ၄.၄ Strike နှင့် Auto-Mute စနစ်
- စည်းကမ်းချိုးဖောက်သည့် Message ကို ချက်ချင်း ဖျက်သိမ်းပြီး မြန်မာ+အင်္ဂလိပ် နှစ်ဘာသာဖြင့် သတိပေးစာ ပို့သည် (Spam မဖြစ်စေရန် Cooldown ထားရှိသည်)။
- Group တွင် Strike အကြိမ်အရေအတွက် (Default: **3 ကြိမ်** — သို့မဟုတ် NSFW Media ဖြစ်ပါက ချက်ချင်း) ပြည့်ပါက Member ကို ယာယီ Mute (`restrict_chat_member` — Default: **မိနစ် 60**) လုပ်ပြီး `ADMIN_IDS` ထံ Alert ပို့ကာ `Moderation Logs` Tab တွင် မှတ်တမ်းတင်သည်။

---

## ၅။ ပိတ်ပင်ထားသော စကားလုံးများ (Blocked Keywords) နှင့် Admin မှ ပြင်ဆင်နည်း

### ၅.၁ လက်ရှိ Built-in ပိတ်ပင်ထားသော စကားလုံး အမျိုးအစားများ (`lib/moderation.py`)
1. **English NSFW & Nudity Words (`_EN_NSFW_WORDS`, `_EN_NSFW_PHRASES`):**  
   `nude`, `nudes`, `nudity`, `porn`, `porno`, `pornography`, `pornhub`, `xvideos`, `xnxx`, `xhamster`, `redtube`, `youporn`, `onlyfans`, `hentai`, `nsfw`, `xxx`, `sexting`, `blowjob`, `handjob`, `rimjob`, `footjob`, `cumshot`, `creampie`, `gangbang`, `bukkake`, `deepthroat`, `dildo`, `vibrator`, `masturbate`, `masturbation`, `jerkoff`, `jackoff`, `fap`, `pussy`, `vagina`, `penis`, `cock`, `dick`, `boobs`, `tits`, `titties`, `clit`, `clitoris`, `orgasm`, `anal`, `bdsm`, `incest`, `bestiality`, `pedophile`, `pedophilia`, `pedo`, `csam`, `milf`, `horny`, `erotic`, `stripper`, `camgirl`, `camboy`, `chaturbate`, `slutty`, `send nudes`, `dick pic`, `naked pic`, `child porn`, `18+ video`, `sex video` စသည်။
2. **English Harassment, Profanity & Threats (`_EN_HARASSMENT_WORDS`, `_EN_HARASSMENT_PHRASES`):**  
   `fuck` (နှင့် `fucking`, `fucker`, `motherfucker`), `shit` (`bullshit`, `dipshit`), `bitch`, `asshole`, `bastard`, `cunt`, `whore`, `slut`, `fag`, `faggot`, `retard`, `nigger`, `nigga`, `kys`, `kill yourself`, `go die`, `hang yourself`, `commit suicide`, `i will kill you`, `shoot up the school`, `stab you`, `beat you up`, `stfu`, `gtfo` စသည်။  
   *(အထက်ပါ စကားလုံးများကို `f**k`, `f u c k`, `s3x`, `p0rn`, Cyrillic Lookalike များဖြင့် ရေးသားလျှင်လည်း ဖမ်းမိသည်)*
3. **Burmese Unicode NSFW (`_MM_NSFW_TERMS`):**  
   `လီး`, `စောက်ပတ်`, `စောက်ဖုတ်`, `ဖာသည်`, `ဖာခေါင်း`, `ပြည့်တန်ဆာ`, `မိန်းမပျက်`, `မအေလိုး`, `နှမလိုး`, `အမေလိုး`, `ဖင်လိုး`, `ဖင်ခံ`, `ဖင်ချ`, `လိုးမယ်`, `လိုးချင်`, `ဂွင်းထု`, `အပြာကား`, `အပြာပုံ`, `ညစ်ညမ်းပုံ`, `ညစ်ညမ်းစာ`, `ကိုယ်တုံးလုံး`, `အဝတ်ချွတ်`, `အဝတ်မပါ`, `နို့ကိုင်`, `နို့ပြ`, `မုဒိမ်း`, `လိင်ဆက်ဆံ`, `တဏှာရူး` စသည်။
4. **Burmese Unicode Harassment & Threats (`_MM_HARASSMENT_TERMS`):**  
   `စောက်ခွက်`, `စောက်ကောင်`, `စောက်ရူး`, `စောက်သုံးမကျ`, `စောက်ကျင့်`, `စောက်ပေါ`, `လီးပဲ`, `ခွေးမသား`, `ခွေးသား`, `ခွေးသူတောင်းစား`, `ကလေကချေ`, `မင်းသေလိုက်`, `နင်သေလိုက်`, `သေလိုက်တော့`, `ကိုယ့်ကိုယ်ကိုယ်သတ်သေ`, `သတ်ပစ်မယ်`, `ရိုက်သတ်မယ်`, `ငတုံးကောင်` စသည်။ *(Zawgyi-One ဖြင့် ရိုက်လျှင်လည်း ဖမ်းမိသည်)*
5. **Romanized Burmese / Burglish (`_BURGLISH_PHRASES`):**  
   `ma aye loe`, `hnama loe`, `lee pal`, `lee loe`, `sauk pat`, `sauk phat`, `sout pat`, `sauk yuu`, `sauk kaung`, `sauk thone ma kya`, `phar thal`, `phar thay`, `khway ma thar`, `khway thar`, `a pyar kar`, `apya kar`, `gwin htu`, `ko tone lone` စသည်။
6. **Media Filename & Sticker Pack (`_MEDIA_NAME_NSFW_RE`):**  
   `porn`, `nude`, `nudes`, `nsfw`, `hentai`, `xxx`, `18+`, `boobs`, `tits`, `pussy`, `dick`, `cock`, `onlyfans`, `ahegao`, `lewd`, `bdsm`, `sex`, `erotic`, `apya`, `ညစ်ညမ်း`, `အပြာ`။

### ၅.၂ Admin မှ Blocked Keywords များကို ပြင်ဆင်နည်း (Code ပြင်ရန် မလိုပါ!)

#### နည်းလမ်း (၁) — Admin Panel ခလုတ်များဖြင့် ချက်ချင်း ပြင်ဆင်ခြင်း (Command ရိုက်ရန် မလိုပါ!)
Private DM တွင် **👨‍💼 Admin Panel → 🚫 စကားလုံး စီမံခန့်ခွဲမှု (Keywords)** ခလုတ်ကို နှိပ်၍ -
- **➕ Add Blocked Word** နှိပ်ပြီး စကားလုံး ရိုက်ထည့်ရုံဖြင့် တားမြစ်စကားလုံး ထည့်နိုင်သည်။
- **➖ Remove Blocked** နှိပ်ပြီး ဖျက်လိုသော စကားလုံး ခလုတ်ကို တစ်ချက်နှိပ်ရုံဖြင့် ဖယ်ရှားနိုင်သည်။
- **➕ Add Whitelist Word / ➖ Remove Whitelist** ခလုတ်များဖြင့် ကျောင်းသင်ခန်းစာအတွက် ခြွင်းချက် (Whitelist) ထည့်/ဖယ် လုပ်နိုင်သည်။
- **🧪 စာသား စမ်းသပ်မည်** ခလုတ်ဖြင့် စာသားတစ်ခု ပိတ်ခံရမည်/မခံရမည် စမ်းသပ်နိုင်သည်။

*(အရေးပေါ် Group ထဲတွင် Command ဖြင့် သုံးလိုပါက `/banword <word>`, `/unbanword <word>`, `/banwords`, `/allowword <word>`, `/unallowword <word>`, `/allowwords`, `/test_mod <text>` တို့လည်း ဆက်လက် အလုပ်လုပ်ပါသည်)*

#### နည်းလမ်း (၂) — Google Sheets `Settings` Tab မှ တိုက်ရိုက် ပြင်ဆင်ခြင်း
`botData` Google Sheet ရှိ **`Settings`** Tab ထဲတွင် အောက်ပါ Key များကို တိုက်ရိုက် Edit လုပ်နိုင်သည် (Comma `,` ခြား၍ ရေးပါ) -
- Key: `mod_banned_words` → Value: `word1, word2, မသင့်တော်စကား`
- Key: `mod_allowed_words` → Value: `whitelist1, whitelist2`
*(Sheet တွင် ပြင်ပြီးပါက Cache TTL စက္ကန့် 120 အတွင်း အလိုအလျောက် သက်ရောက်မည်)*

#### နည်းလမ်း (၃) — Code ထဲမှ Built-in List ကို အပြီးတိုင် ပြင်လိုလျှင်
`lib/moderation.py` ဖိုင်ရှိ `_EN_NSFW_WORDS`, `_EN_HARASSMENT_WORDS`, `_MM_NSFW_TERMS`, `_MM_HARASSMENT_TERMS`, `_BURGLISH_PHRASES` တို့ကို တိုက်ရိုက် ပြင်ဆင်ပြီး GitHub သို့ Push လုပ်နိုင်သည်။

---

## ၆။ ခလုတ်မီနူးများ (Buttons) နှင့် Admin Commands

Private DM တွင် Command များ အလွတ်ကျက်စရာမလိုဘဲ **👨‍💼 Admin Panel** ခလုတ်မှတဆင့် အောက်ပါတို့ကို ခလုတ်ဖြင့် တိုက်ရိုက် နှိပ်သုံးနိုင်ပါသည် -
- **📊 စာရင်း (Stats)** (`/stats`) — ယနေ့နှင့် ဤလ (MMT) လှူဒါန်းငွေ စာရင်း
- **💳 အကောင့်များ** (`/accounts`) — တန်းအလိုက် ငွေလွှဲအကောင့်များ
- **📢 Broadcast ပို့မည်** (`/broadcast`) — Bot သုံးဖူးသူ အားလုံးထံ သတင်းစကား ပို့မည်
- **🛡️ ကျောင်းလုံခြုံရေး (Groups & Channels)** (`/mod_status`, `/mod_settings`) — Group/Channel တစ်ခုချင်းစီအတွက် `Standard` / `Homework` / `Lockdown` ခလုတ်များနှင့် Toggle များ ပြင်မည်
- **🚫 စကားလုံး စီမံခန့်ခွဲမှု (Keywords)** (`/banword`, `/unbanword`, `/allowword`, `/unallowword`) — Blocked & Whitelist စကားလုံးများ ခလုတ်ဖြင့် ထည့်/ဖယ် လုပ်မည်
- **📜 မှတ်တမ်းများ (Logs)** (`/mod_logs`) — နောက်ဆုံး ဖျက်သိမ်း/Mute မှတ်တမ်း ၁၀ ခု
- **🧪 စာသား စမ်းသပ်မည်** (`/test_mod <text>`) — စာသားစစ်ဆေးမှု စမ်းသပ်မည်
- **Group တွင် Mute ဖြုတ်ရန်:** User ၏ Message ကို Reply ပြန်၍ `/unmute` (သို့) `/unmute <user_id>`

---

## ၇။ Google Sheets Tab များ ဖွဲ့စည်းပုံ

1. **`Donations` (၁၄ ကော်လံ):** `Submitted At`, `Student ID`, `Class`, `Payment Method`, `Entered Amount (Ks)`, `SS Amount (Ks)`, `Transaction Date & Time`, `From Account`, `To Account`, `Transaction ID`, `Screenshot Link`, `Submitted By`, `Telegram User ID`, `Amount Match`
2. **`Payment Accounts`:** `Class`, `KBZ Name`, `KBZ Number`, `Wave Name`, `Wave Number`, `NUG Name`, `NUG Number`, `Active`
3. **`Settings`:** `Key`, `Value` (`welcome_message`, `thank_you_message`, `mod_banned_words`, `mod_allowed_words`)
4. **`Users`:** `User ID`, `Username`, `First Seen`
5. **`Monitored Chats`:** Bot စောင့်ကြည့်နေသော Group/Channel စာရင်း (`Chat ID`, `Title`, `Type`, `Status`, `Updated At`)
6. **`Moderation Settings`:** `GLOBAL` နှင့် Chat တစ်ခုချင်းစီ၏ Setting များ (`Links Admin Only`, `Harassment Proof`, `Nude Proof`, `Media Lock`, `Auto Mute Strikes`, `Warn In Chat`, `Updated At`, `Homework Mode`)
7. **`Moderation Logs`:** စည်းကမ်းချိုးဖောက်မှု မှတ်တမ်းများ

---

## ၈။ Group/Channel များတွင် Bot ထည့်သွင်းခြင်းနှင့် Deploy လမ်းညွှန်

1. **အလွယ်ကူဆုံး 1-Tap နည်းလမ်းဖြင့် Group / Channel များ ထည့်သွင်းပါ (Admin Permission အလိုအလျောက်ပါဝင်သည်):**
   - Bot DM ထဲရှိ **👨‍💼 Admin Panel → ➕ Group / Channel ထည့်မည်** ကို နှိပ်ပါ။
   - **➕ Add to Group (Auto-Admin)** (သို့) **📢 Add to Channel (Auto-Admin)** ခလုတ်ကို နှိပ်ပြီး မိမိထည့်လိုသော ကျောင်း Group/Channel ကို ရွေးလိုက်ရုံဖြင့် `Delete Messages` နှင့် `Restrict/Ban Members` Permission များ အလိုအလျောက် ရွေးချယ်ပြီးသားဖြင့် Admin ခန့်ပြီးသား ဖြစ်သွားပါမည်။
   - Bot ထည့်လိုက်သည်နှင့် Admin DM ထဲသို့ **🛡️ Standard / 📚 Homework / 🔒 Lockdown** ခလုတ် ၃ ခုပါ Onboarding Card ချက်ချင်း ဝင်လာမည်ဖြစ်၍ Group ၁ ခုချင်းစီကို တစ်ချက်နှိပ်ရုံဖြင့် ချက်ချင်း Setup လုပ်နိုင်သည်။
   - Bot ထည့်ပြီးသား Group/Channel များကိုပါ စာရင်းသွင်းလိုပါက **🔗 Register Existing Chat** ကို နှိပ်ပြီး Post ၁ ခု Forward လုပ်ခြင်း (သို့) `@username` / `-100...` ID ရိုက်ထည့်ခြင်းဖြင့် ချက်ချင်း စာရင်းသွင်းနိုင်သည်။
   - *(အကယ်၍ `GLOBAL` Policy ကို ချိန်ညှိထားပါက အသစ်ထည့်သမျှ Group/Channel တိုင်းတွင် ထို GLOBAL စည်းမျဉ်းများ အလိုအလျောက် သက်ရောက်မည်ဖြစ်ပြီး Homework Group များကိုသာ `📚 Homework` နှိပ်ပြောင်းပေးရုံသာ လိုအပ်ပါသည်)*
2. **Vercel Setup & Environment Variables:**
   - `BOT_TOKEN`, `ADMIN_IDS`, `ALLOWED_CHAT_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON_BASE64`, `GOOGLE_SPREADSHEET_ID`, `GOOGLE_DRIVE_FOLDER_ID`, `OCR_SPACE_API_KEY`, `WEBHOOK_SECRET`, `RATE_LIMIT_SECONDS`
   - *(Optional AI Image/Text Moderation အတွက် `SIGHTENGINE_API_USER`/`SIGHTENGINE_API_SECRET` သို့မဟုတ် `OPENAI_API_KEY` သို့မဟုတ် Valid `AIza...` `GEMINI_API_KEY` ထည့်နိုင်သည်)*
3. **Endpoints:**
   - Health Check: `GET https://donate-for-school.vercel.app/api/index`
   - Sheet Tab Setup: `GET https://donate-for-school.vercel.app/api/setup`
   - Webhook URL: `https://donate-for-school.vercel.app/api/index` (`allowed_updates`: `message`, `edited_message`, `channel_post`, `edited_channel_post`, `callback_query`, `my_chat_member`, `chat_member`)

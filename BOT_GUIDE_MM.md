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

## ၂။ ကျောင်းသား / လှူဒါန်းသူများ အသုံးပြုနည်း

Bot ကို Private Chat (DM) တွင် ဖွင့်၍ အောက်ပါအတိုင်း အဆင့်ဆင့် လုပ်ဆောင်ရပါမည် -

1. **`/start` နှိပ်ပါ**
   - သင်သည် `ALLOWED_CHAT_ID` Channel/Group ၏ အဖွဲ့ဝင် ဖြစ်ပါက ကြိုဆိုစာနှင့် **🚀 ဆက်လုပ်ရန်** ခလုတ် ပေါ်လာမည်။
2. **Student ID ရိုက်ထည့်ပါ**
   - ဥပမာ `g9A-001` သို့မဟုတ် `G9A001` (Bot မှ အလိုအလျောက် စာလုံးကြီး `G9A001` အဖြစ် ပြောင်းလဲပေးသည်)။
3. **တန်း (Class / Grade) ရွေးချယ်ပါ**
   - `Payment Accounts` Sheet ထဲမှ အတန်းခလုတ်များ (ဥပမာ Grade 6 – Grade 11) ပေါ်လာမည်။
4. **ငွေလွှဲနည်းလမ်း (KBZPay / WavePay / NUGPay) ရွေးချယ်ပါ**
   - ရွေးချယ်လိုက်သော အတန်းအတွက် Active ဖြစ်နေသော ငွေလွှဲအကောင့်အမည်နှင့် ဖုန်းနံပါတ် / NUG ID ကို ပြသပေးမည်။
5. **လှူဒါန်းမည့် ပမာဏ ရိုက်ထည့်ပါ**
   - ဂဏန်းသက်သက် (ဥပမာ `50000`) ရိုက်ထည့်ပါ။
6. **Transaction Screenshot (၁ ပုံ) ပေးပို့ပါ**
   - Bot မှ OCR ဖြင့် အောက်ပါတို့ကို စစ်ဆေးပါမည် -
     - Status သည် `Success` / `Complete` ဖြစ်ရမည်။
     - **Transaction ID ထပ်မနေစေရ:** တူညီသော Student ID အတွက် TX ID တစ်ခုတည်းကို နှစ်ခါတင်၍မရပါ။ *(ကျောင်းသား ၂ ဦးအတွက် SS တစ်ပုံတည်း မျှဝေသုံးစွဲပါက Student ID မတူသဖြင့် ခွင့်ပြုထားပြီး `AMOUNT_NOTE` ဖြင့် မှတ်ချက်ပြပေးသည်)*
     - ငွေလွှဲလက်ခံမည့် Account (`To Account`) ကိုက်ညီမှု ရှိ/မရှိ စစ်ဆေးသည်။
   - အောင်မြင်ပါက Screenshot ကို Drive သို့တင်၍ Sheets တွင် မှတ်တမ်းသွင်းပြီး ကျေးဇူးတင်စာနှင့်အတူ **🎓 လက်မှတ် ထုတ်ယူမည်** / **✏️ အမည်ပြောင်းပြီး ထုတ်ယူမည်** ခလုတ်များ ပို့ပေးပါမည်။
7. **အချိန်မရွေး Cancel လုပ်ရန်:** `/cancel` နှိပ်နိုင်သည်။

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
4. **Strict Media Lock Mode (`/mod_settings` မှ ဖွင့်နိုင်):** ဖွင့်ထားပါက Member များ ပုံ/Video/Sticker လုံးဝ ပို့ခွင့်မရှိဘဲ Admin များသာ ပို့နိုင်သည်။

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

#### နည်းလမ်း (၁) — Telegram Command ဖြင့် ချက်ချင်း ပြင်ဆင်ခြင်း
- **တားမြစ်စကားလုံး အသစ်ထည့်ရန်:**  
  `/banword <စကားလုံး>` (ဥပမာ - `/banword scammer` သို့မဟုတ် `/banword လောင်းကစား`)
- **ထည့်ထားသော စကားလုံး ပြန်ဖယ်ရန်:**  
  `/unbanword <စကားလုံး>`
- **ထည့်ထားသည့် စာရင်းကြည့်ရန်:**  
  `/banwords`
- **Built-in စကားလုံး တစ်ခုကို ကျောင်းသင်ခန်းစာအတွက် ခြွင်းချက် (Whitelist) ပေးရန်:**  
  `/allowword <စကားလုံး>` (ထိုစကားလုံးကို Moderation စစ်ဆေးမှုမှ ချန်လှပ်ပေးမည်)
- **ခြွင်းချက် (Whitelist) ပြန်ဖယ်ရန် / စာရင်းကြည့်ရန်:**  
  `/unallowword <စကားလုံး>` နှင့် `/allowwords`
- **စာသားတစ်ခု ပိတ်ခံရမည်/မခံရမည် စမ်းသပ်ရန်:**  
  `/test_mod <စမ်းသပ်လိုသော စာသား>`

#### နည်းလမ်း (၂) — Google Sheets `Settings` Tab မှ တိုက်ရိုက် ပြင်ဆင်ခြင်း
`botData` Google Sheet ရှိ **`Settings`** Tab ထဲတွင် အောက်ပါ Key များကို တိုက်ရိုက် Edit လုပ်နိုင်သည် (Comma `,` ခြား၍ ရေးပါ) -
- Key: `mod_banned_words` → Value: `word1, word2, မသင့်တော်စကား`
- Key: `mod_allowed_words` → Value: `whitelist1, whitelist2`
*(Sheet တွင် ပြင်ပြီးပါက Cache TTL စက္ကန့် 120 အတွင်း အလိုအလျောက် သက်ရောက်မည်)*

#### နည်းလမ်း (၃) — Code ထဲမှ Built-in List ကို အပြီးတိုင် ပြင်လိုလျှင်
`lib/moderation.py` ဖိုင်ရှိ `_EN_NSFW_WORDS`, `_EN_HARASSMENT_WORDS`, `_MM_NSFW_TERMS`, `_MM_HARASSMENT_TERMS`, `_BURGLISH_PHRASES` တို့ကို တိုက်ရိုက် ပြင်ဆင်ပြီး GitHub သို့ Push လုပ်နိုင်သည်။

---

## ၆။ Admin Command များ အပြည့်အစုံ

*(Global `ADMIN_IDS` များ Private DM တွင် သုံးနိုင်ပြီး၊ Group Admin များ Group ထဲတွင် Moderation Command များကို သုံးနိုင်သည်)*

| Command | လုပ်ဆောင်ချက် |
|---|---|
| `/admin` | Admin မီနူး အပြည့်အစုံ ပြသမည် |
| `/stats` | ယနေ့နှင့် ဤလ (MMT) လှူဒါန်းငွေ စာရင်း (KBZ / Wave / NUG နှင့် တန်းအလိုက်) |
| `/accounts` | တန်းအလိုက် ငွေလွှဲအကောင့်များ ကြည့်မည် |
| `/broadcast` | Bot သုံးဖူးသူ အားလုံးထံ သတင်းစကား တစ်ပြိုင်နက် ပို့မည် |
| `/mod_status` | Bot ပါဝင်နေသော Group/Channel အားလုံးနှင့် Bot ၏ Admin/Delete Permission စစ်မည် |
| `/mod_settings` | `GLOBAL` သို့မဟုတ် Chat တစ်ခုချင်းအလိုက် Inline ခလုတ်များဖြင့် Rule များ ဖွင့်/ပိတ်မည် |
| `/banword <word>` | တားမြစ်စကားလုံး အသစ်ထည့်မည် |
| `/unbanword <word>` | Custom တားမြစ်စကားလုံး ဖယ်မည် |
| `/banwords` | Custom တားမြစ်စကားလုံး စာရင်းကြည့်မည် |
| `/allowword <word>` | ခြွင်းချက် (Whitelist) စကားလုံး ထည့်မည် |
| `/unallowword <word>` | ခြွင်းချက် စကားလုံး ဖယ်မည် |
| `/allowwords` | ခြွင်းချက် စကားလုံး စာရင်းကြည့်မည် |
| `/mod_logs` | နောက်ဆုံး ဖျက်သိမ်း/Mute လုပ်ခဲ့သည့် မှတ်တမ်း ၁၀ ခု ကြည့်မည် |
| `/unmute` | Group တွင် User ၏ Message ကို Reply ပြန်၍ `/unmute` (သို့) `/unmute <user_id>` ဖြင့် Mute ဖြုတ်မည် |
| `/test_mod <text>` | စာသားတစ်ခုကို Link/Harassment/NSFW ဖမ်း/မဖမ်း စမ်းသပ်စစ်ဆေးမည် |

---

## ၇။ Google Sheets Tab များ ဖွဲ့စည်းပုံ

1. **`Donations` (၁၄ ကော်လံ):** `Submitted At`, `Student ID`, `Class`, `Payment Method`, `Entered Amount (Ks)`, `SS Amount (Ks)`, `Transaction Date & Time`, `From Account`, `To Account`, `Transaction ID`, `Screenshot Link`, `Submitted By`, `Telegram User ID`, `Amount Match`
2. **`Payment Accounts`:** `Class`, `KBZ Name`, `KBZ Number`, `Wave Name`, `Wave Number`, `NUG Name`, `NUG Number`, `Active`
3. **`Settings`:** `Key`, `Value` (`welcome_message`, `thank_you_message`, `mod_banned_words`, `mod_allowed_words`)
4. **`Users`:** `User ID`, `Username`, `First Seen`
5. **`Monitored Chats`:** Bot စောင့်ကြည့်နေသော Group/Channel စာရင်း (`Chat ID`, `Title`, `Type`, `Status`, `Updated At`)
6. **`Moderation Settings`:** `GLOBAL` နှင့် Chat တစ်ခုချင်းစီ၏ Setting များ (`Links Admin Only`, `Harassment Proof`, `Nude Proof`, `Media Lock`, `Auto Mute Strikes`, `Warn In Chat`)
7. **`Moderation Logs`:** စည်းကမ်းချိုးဖောက်မှု မှတ်တမ်းများ

---

## ၈။ Group/Channel များတွင် Bot ထည့်သွင်းခြင်းနှင့် Deploy လမ်းညွှန်

1. **Group / Channel များတွင် Admin ခန့်အပ်ပါ:**
   - `@khantsschoolassistantbot` ကို ကျောင်း Group နှင့် Channel အားလုံးတွင် **Administrator** အဖြစ် ထည့်သွင်းပြီး **Delete Messages** နှင့် **Ban / Restrict Users** Permission များ ဖွင့်ပေးပါ။
   - *(Bot တွင် Group Privacy Mode ဖွင့်ထားပါက Admin မဟုတ်လျှင် Member စာများကို ဖတ်၍မရပါ — ထို့ကြောင့် Admin ခန့်ရန် မဖြစ်မနေ လိုအပ်သည်)*
2. **Vercel Setup & Environment Variables:**
   - `BOT_TOKEN`, `ADMIN_IDS`, `ALLOWED_CHAT_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON_BASE64`, `GOOGLE_SPREADSHEET_ID`, `GOOGLE_DRIVE_FOLDER_ID`, `OCR_SPACE_API_KEY`, `WEBHOOK_SECRET`, `RATE_LIMIT_SECONDS`
   - *(Optional AI Image/Text Moderation အတွက် `SIGHTENGINE_API_USER`/`SIGHTENGINE_API_SECRET` သို့မဟုတ် `OPENAI_API_KEY` သို့မဟုတ် Valid `AIza...` `GEMINI_API_KEY` ထည့်နိုင်သည်)*
3. **Endpoints:**
   - Health Check: `GET https://donate-for-school.vercel.app/api/index`
   - Sheet Tab Setup: `GET https://donate-for-school.vercel.app/api/setup`
   - Webhook URL: `https://donate-for-school.vercel.app/api/index` (`allowed_updates`: `message`, `edited_message`, `channel_post`, `edited_channel_post`, `callback_query`, `my_chat_member`, `chat_member`)

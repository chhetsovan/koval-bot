"""
Koval Bot - Telegram Group Bot (50 commands, protected content)
Install:  pip install -r requirements.txt
Run:      BOT_TOKEN=xxxx python koval_bot.py
Optional: GEMINI_API_KEY=xxxx  (សម្រាប់ /ask, /summary និងជជែកឆ្លាតវៃ)
"""
import asyncio
import itertools
import time
import ast
import csv
import io
import datetime as dt
import json
import operator
import os
import random
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote as url_quote
from zoneinfo import ZoneInfo

import html
import httpx
from telegram import ChatPermissions, Update
from telegram.ext import (ApplicationHandlerStop, Application, CommandHandler, ContextTypes, Defaults,
                          ExtBot, MessageHandler, filters)

BOT_DELETE_SECONDS = 5 * 60 * 60        # សារ bot ក្នុងក្រុម លុបបន្ទាប់ពី 5 ម៉ោង
PRIVATE_DELETE_SECONDS = 15 * 60        # សារ bot ក្នុង chat ផ្ទាល់ លុបបន្ទាប់ពី 15 នាទី
INACTIVE_DAYS = 15  # សមាជិកមិនមានសកម្មភាពលើសនេះ នឹងត្រូវ Ban
MEMBER_DELETE_SECONDS = 24 * 60 * 60  # សារសមាជិកក្នុងក្រុម លុបបន្ទាប់ពី 24 ម៉ោង
NO_DELETE = {"sendPoll"}   # មិនលុប poll ព្រោះលុបហើយ vote ក៏បាត់

from khmer_food import FOODS, THAI_FOODS

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
AI_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("ANTHROPIC_API_KEY", "")).strip()
AI_MODEL = os.getenv("AI_MODEL", "gemini-flash-latest")
FINNHUB_KEY = os.getenv("FINNHUB_KEY", "").strip()
# ក្រុមដែលអនុញ្ញាតឱ្យប្រើ bot (ដាក់លេខ Chat ID បំបែកដោយក្បៀស)។ ទទេ = អនុញ្ញាតគ្រប់ក្រុម
TZ = ZoneInfo("Asia/Phnom_Penh")
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DATA_FILE = os.path.join(DATA_DIR, "koval_data.json")

SYSTEM = ("អ្នកគឺជា Bot ឈ្មោះ Koval ក្នុង Telegram Group។ ឆ្លើយជាភាសាខ្មែរ (ឬតាមភាសាដែលគេប្រើ) "
          "ស្និទ្ធស្នាល ខ្លី មិនលើស ៥ ប្រយោគ ប្រើ emoji សមរម្យ មិនប្រើពាក្យអសុរស។")

# ---------------------------------------------------------------- storage
try:
    with open(DATA_FILE, encoding="utf-8") as f:
        DATA = json.load(f)
except Exception:
    DATA = {}
for k in ("rules", "welcome", "scores", "stats", "warns", "birthdays", "daily"):
    DATA.setdefault(k, {})
HISTORY = {}  # chat_id -> last messages (in memory)


def save():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=False)


# ---------------------------------------------------------------- helpers
HEADERS = {"User-Agent": "KovalBot/1.0"}


async def get_json(url, **params):
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
        r = await c.get(url, params=params, headers=HEADERS)
        r.raise_for_status()
        return r.json()


async def get_text(url):
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
        r = await c.get(url, headers=HEADERS)
        r.raise_for_status()
        return r.text


LAST_AI_ERROR = ""


async def ai(prompt, system=SYSTEM):
    global LAST_AI_ERROR
    LAST_AI_ERROR = ""
    if not AI_KEY:
        LAST_AI_ERROR = "GEMINI_API_KEY ទទេ (មិនទាន់កំណត់ក្នុង Variables)"
        print("[AI]", LAST_AI_ERROR)
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{AI_MODEL}:generateContent",
                headers={"x-goog-api-key": AI_KEY},
                json={"systemInstruction": {"parts": [{"text": system}]},
                      "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                      "generationConfig": {"maxOutputTokens": 2000}})
        if r.status_code != 200:
            LAST_AI_ERROR = f"HTTP {r.status_code}: {r.text[:300]}"
            print("[AI]", LAST_AI_ERROR)
            return None
        data = r.json()
        cands = data.get("candidates") or []
        if not cands:
            LAST_AI_ERROR = f"គ្មាន candidates: {str(data)[:300]}"
            print("[AI]", LAST_AI_ERROR)
            return None
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            LAST_AI_ERROR = f"ចម្លើយទទេ finishReason={cands[0].get('finishReason')}"
            print("[AI]", LAST_AI_ERROR)
            return None
        return text
    except Exception as e:
        LAST_AI_ERROR = repr(e)
        print("[AI] error:", LAST_AI_ERROR)
        return None


async def is_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat, user = update.effective_chat, update.effective_user
    if chat.type == "private":
        return True
    m = await ctx.bot.get_chat_member(chat.id, user.id)
    return m.status in ("administrator", "creator")


def args_text(ctx):
    return " ".join(ctx.args).strip()


async def rss(url, n=5):
    root = ET.fromstring(await get_text(url))
    items = root.findall(".//item")[:n]
    return [(i.findtext("title", ""), i.findtext("link", "")) for i in items]


def add_score(chat_id, user, pts=1):
    s = DATA["scores"].setdefault(str(chat_id), {}).setdefault(
        str(user.id), {"name": user.first_name, "pts": 0})
    s["pts"] += pts
    s["name"] = user.first_name
    save()


# ---------------------------------------------------------------- content
JOKES = ["ហេតុអ្វីកុំព្យូទ័រមិនឃ្លាន? ព្រោះវាមាន Byte ជានិច្ច 😄",
         "គ្រូសួរ៖ បើអ្នកមាន ១០ ដុល្លារ ហើយខ្ចីខ្ញុំ ៥ ដុល្លារ អ្នកនៅសល់ប៉ុន្មាន? សិស្ស៖ ១០ ដុល្លារ លោកគ្រូ! 🤣",
         "ម្តាយសួរ៖ ហេតុអ្វីមិនរៀន? កូន៖ ព្រោះខ្ញុំខ្លាចចេះច្រើនជាងគ្រូ 😎",
         "ហេតុអ្វីទូរស័ព្ទទៅពេទ្យ? ព្រោះវាមាន Virus 🤒📱"]
RIDDLES = [("អ្វីដែលដើរមិនមានជើង ហើយយំមិនមានភ្នែក?", "ពពក"),
           ("អ្វីដែលកាន់តែយកចេញកាន់តែធំ?", "រណ្តៅ"),
           ("អ្វីដែលមានមាត់តែមិនញ៉ាំ មានគ្រែតែមិនដេក?", "ទន្លេ"),
           ("អ្វីដែលមានមួយក្បាលពីរភ្នែក?", "ម្ជុល")]
FACTS = ["ទឹកឃ្មុំមិនដែលខូចទេ 🍯", "ត្រីមឹកមាន ៣ បេះដូង 🐙",
         "ប្រាសាទអង្គរវត្តជាសំណង់សាសនាធំបំផុតលើពិភពលោក 🛕",
         "ផ្កាយ Venus វិលបញ្ច្រាសទិសនឹងភពភាគច្រើន 🪐"]
QUIZ = [("រាជធានីនៃកម្ពុជាឈ្មោះអ្វី?", "ភ្នំពេញ"),
        ("១២ x ១២ ស្មើប៉ុន្មាន?", "144"),
        ("ទន្លេធំបំផុតក្នុងកម្ពុជាឈ្មោះអ្វី?", "មេគង្គ"),
        ("សប្តាហ៍មានប៉ុន្មានថ្ងៃ?", "7"),
        ("ភពណាជិតព្រះអាទិត្យជាងគេ?", "ពុធ")]
WORDS = ["python", "telegram", "cambodia", "angkor", "friend", "computer", "monkey", "rainbow"]
TZ_ALIAS = {"cambodia": "Asia/Phnom_Penh", "thailand": "Asia/Bangkok", "japan": "Asia/Tokyo",
            "china": "Asia/Shanghai", "korea": "Asia/Seoul", "usa": "America/New_York",
            "uk": "Europe/London", "france": "Europe/Paris", "australia": "Australia/Sydney"}
WX = {0: "ថ្លា ☀️", 1: "ភាគច្រើនថ្លា 🌤", 2: "មានពពកខ្លះ ⛅", 3: "ស្រទាប់ពពក ☁️", 45: "អ័ព្ទ 🌫",
      51: "ភ្លៀងរលឹម 🌦", 61: "ភ្លៀង 🌧", 63: "ភ្លៀងខ្លាំង 🌧", 80: "ភ្លៀងស្រោច 🌦", 95: "ផ្គររន្ទះ ⛈"}
HOLIDAYS_KH = {"01-01": "ទិវាចូលឆ្នាំសកល", "01-07": "ទិវាជ័យជម្នះលើរបបប្រល័យពូជសាសន៍",
               "03-08": "ទិវានារីអន្តរជាតិ", "05-01": "ទិវាពលកម្មអន្តរជាតិ",
               "09-24": "ទិវារដ្ឋធម្មនុញ្ញ", "10-29": "ព្រះរាជពិធីគ្រងរាជ្យ",
               "11-09": "ទិវាបុណ្យឯករាជ្យជាតិ", "12-10": "ទិវាសិទ្ធិមនុស្ស"}


# ---------------------------------------------------------------- generated game content (100+ each)
TRUTH_ITEMS = ["លាក់ការពិតពីមិត្តភក្តិ", "ហៅមិត្តដោយឈ្មោះក្រៅ", "ភ្លេចនាទីសំខាន់ៗ", "ខ្ចីលុយមិនបានសង",
               "ទៅដល់ហាងដោយមិនមានលុយ", "ដើរចូលថ្នាក់ខុស", "ហៅឈ្មោះមនុស្សខុស", "ចាំក្តីសុបិនចម្លែក",
               "ញ៉ាំអាហារចម្លែកមួយ", "ជឿរឿងកំប្លែងដោយមិនដឹង"]
TRUTH_FRAMES = ["តើអ្នកធ្លាប់{x}ទេ?", "អ្វីជារឿងដែលអ្នក{x} ហើយមិនដែលប្រាប់នរណា?",
                "ពេលណាដែលអ្នក{x} ហើយខ្មាស់ខ្លាំងបំផុត?", "បើអ្នកអាច{x}ម្តង តើអ្នកនឹងធ្វើនៅឯណា?",
                "តើអ្នកធ្លាប់{x}ដោយមិនមានអ្នកដឹងទេឬ?", "ពេលណាដែលអ្នក{x} ហើយបានរៀនមេរៀនសំខាន់?",
                "តើអ្នកធ្លាប់{x}ពេលកំពុងប្រញាប់បំផុតទេ?", "ប្រសិនបើអ្នកអាច{x}ដោយគ្មានផលវិបាក តើអ្នកនឹងធ្វើទេ?",
                "តើអ្នកធ្លាប់{x}ហើយគិតថាខ្លួនឯងឆ្លាតទេ?", "អ្នកធ្លាប់{x}ជាមួយនរណាម្នាក់ក្នុងក្រុមនេះទេ?"]
TRUTHS = [f.format(x=x) for f in TRUTH_FRAMES for x in TRUTH_ITEMS]

DARE_ACTIONS = ["ផ្ញើសារសំឡេងច្រៀង", "ថតវីដេអូរាំ", "សរសេរកំណាព្យខ្លី", "និយាយជាភាសាចម្លែក",
                "ធ្វើម្ហូបមួយមុខ", "ដាក់រូបកំប្លែងជា Profile", "សរសើរមនុស្សម្នាក់", "ហៅទូរស័ព្ទសួរសុខទុក្ខមិត្ត",
                "ដើរដោយជើងម្ខាង", "ផ្ញើ Sticker ប្លែកបំផុត", "ធ្វើម៉ាស្ការមុខ", "និយាយរឿងកំប្លែង ១ ឃ្លា"]
DARE_OBJECTS = ["ក្នុង ១ នាទី", "ជាមួយមិត្តម្នាក់", "នៅក្នុងក្រុម", "ដោយសំឡេងខ្ពស់", "ដោយភ្នែកបិទ",
                "ក្នុងរយៈពេល ៣០ វិនាទី", "ដោយមិនញញឹម", "ជាមួយស្តាប់ចង្វាក់", "ដោយសម្លេងបុរាណ", "ដោយស្ងាត់ៗ"]
DARES = [f"{a} {o}" for a in DARE_ACTIONS for o in DARE_OBJECTS]

ROAST_TRAITS = ["ងងុយដេកជាងឆ្មា", "ឆាតលឿនជាង Wi-Fi", "យឺតជាងអណ្តើក", "ចូលចិត្តសន្យាច្រើន",
                "ហូបច្រើនជាងគេ", "ញញឹមបានពេញមួយថ្ងៃ", "ចាប់ផ្តើមធ្វើការនៅម៉ោងចុងក្រោយ",
                "ចូលចិត្តលេងហ្គេមពេលយប់", "ភ្លេចលុយខ្ចីរបស់អ្នកដទៃ", "និយាយច្រើនជាងឮ"]
ROAST_CLOSE = ["😹", "🤭", "🐢", "😜", "🙃", "🤣", "😎", "🫠", "🥴", "🤪"]
ROASTS = [f"{{n}} {t} {e}" for t in ROAST_TRAITS for e in ROAST_CLOSE]

PRAISE_TRAITS = ["ជាមនុស្សដ៏អស្ចារ្យ", "ញញឹមស្រស់ណាស់", "ធ្វើឱ្យក្រុមសប្បាយ", "ឆ្លាតខ្លាំងណាស់",
                 "ចិត្តល្អណាស់", "ខិតខំល្អជានិច្ច", "ស្មោះត្រង់ជានិច្ច", "មានទឹកចិត្តល្អ",
                 "ពូកែសម្របខ្លួន", "មានទេពកោសល្យ"]
PRAISE_CLOSE = ["🌟", "😊", "🎉", "🧠", "💖", "💪", "🌸", "🙌", "✨", "🥰"]
COMPLIMENTS = [f"{{n}} {t} {e}" for t in PRAISE_TRAITS for e in PRAISE_CLOSE]

QUOTE_VALUES = ["សេចក្តីស្មោះត្រង់", "ការខិតខំ", "ការអត់ធ្មត់", "ក្តីសង្ឃឹម", "ចិត្តមេត្តា",
                "ការសិក្សា", "ភាពក្លាហាន", "ការដឹងគុណ", "សន្តិភាព", "ភាពរីករាយ"]
QUOTE_FRAMES = ["{v} គឺជាកម្លាំងនៃជីវិត 💪", "ចូររក្សា{v}ជានិច្ច 🌟", "{v}នាំអ្នកទៅកាន់ជោគជ័យ 🚀",
                "អ្នកមិនអាចខ្វះ{v}បានទេ 🌸", "រាល់ថ្ងៃគឺជាថ្ងៃថ្មីសម្រាប់{v} ☀️",
                "{v}ធ្វើឱ្យជីវិតមានន័យ ❤️", "ចូរដាក់{v}ជាមុនគេ 🙏", "ជីវិតល្អចាប់ផ្តើមដោយ{v} 🌈",
                "ចូរអរគុណសម្រាប់{v} 🍀", "{v}ជាមិត្តដ៏ល្អបំផុតរបស់អ្នក ✨"]
QUOTES = [f.format(v=v) for f in QUOTE_FRAMES for v in QUOTE_VALUES]

WOULDYOU_OPTIONS = ["មានលុយច្រើនតែគ្មានមិត្ត 💰", "មានមិត្តច្រើនតែគ្មានលុយ 👫", "ហោះបាន ✈️",
                    "មើលមិនឃើញខ្លួនឯង 👻", "ញ៉ាំតែមីមួយជីវិត 🍜", "ញ៉ាំតែបាយមួយជីវិត 🍚",
                    "ដឹងអនាគតមុនគេ 🔮", "ចងចាំអ្វីៗគ្រប់យ៉ាង 🧠", "រស់នៅសម័យបុរាណ 🏯",
                    "រស់នៅអនាគតឆ្ងាយ 🚀", "មានសត្វចិញ្ចឹមចេះនិយាយ 🦜", "និយាយភាសាសត្វគ្រប់ប្រភេទ 🐾",
                    "មានពេលដេកពីរដងក្នុងមួយថ្ងៃ 😴", "មិនដែលងងុយសោះ ⚡", "មានពេលវេលាបន្ថែមមួយថ្ងៃ ⏳"]
WOULDYOU = [f"ជ្រើសរើស៖ {a} 🆚 {b}?" for a, b in itertools.combinations(WOULDYOU_OPTIONS, 2)]


# ---------------------------------------------------------------- [1] chat fun
async def hello(u, c):
    await u.message.reply_text(f"សួស្តី {u.effective_user.first_name}! 👋 ខ្ញុំគឺ Koval សូមស្វាគមន៍ 🎉")


def combo(a, b, sep=" "):
    return random.choice(a) + sep + random.choice(b)


ROAST_WHO = ["{n}", "{n} ហ្នឹង", "{n}អើយ"]
ROAST_TRAIT = ["ងងុយដេក", "ឆាតលឿន", "ចូលចិត្តសន្យា", "ភ្លេចរាល់ថ្ងៃ", "ដើរយឺត", "ហត់ពេលដើរ",
               "ខ្លាចកន្លែងងងឹត", "ចូលចិត្តនិយាយច្រើន", "ញ៉ាំច្រើនជាងគេ", "ចូលចិត្តកុហក", "ខ្មាស់ពេលច្រៀង",
               "ដេកយឺតជាងគេ", "ញញឹមច្រើនពេក", "ចូលចិត្តលេងហ្គេម", "ខ្ជិលលាងចាន", "ចាំរឿងអ្នកដទៃល្អ"]
ROAST_TAIL = ["ជាងឆ្មា 😹", "ជាង Wi-Fi 🤭", "ជាងអណ្តើក 🐢", "ជាងកង់ចាស់ 🚲", "ជាងសត្វឃ្មុំ 🐝",
              "ជាងគ្រូដែលមានពិន្ទុទាប 📚", "ជាងកុំព្យូទ័រចាស់ 💻", "ជាងភ្លៀងរដូវវស្សា 🌧"]

COMP_WHO = ["{n}", "{n} អើយ", "លោក/អ្នក {n}"]
COMP_TRAIT = ["ជាមនុស្សដ៏អស្ចារ្យ", "ញញឹមស្រស់ណាស់", "ធ្វើឱ្យក្រុមសប្បាយ", "ឆ្លាតខ្លាំងណាស់",
              "មានចិត្តល្អ", "ខិតខំមិនចេះនឿយ", "ជាមិត្តដ៏ល្អ", "មានស្នាមញញឹមជួយអ្នកដទៃ",
              "ពូកែពន្យល់ឱ្យងាយយល់", "ចេះស្តាប់អ្នកដទៃ", "មានភាពច្នៃប្រឌិតខ្ពស់", "ទុកចិត្តបានគ្រប់ពេល"]
COMP_TAIL = ["🌟", "😊", "🎉", "🧠", "💪", "❤️", "🙏", "✨"]

TRUTH_Q = ["អ្វីដែលអ្នកខ្មាសជាងគេ?", "មនុស្សដំបូងដែលអ្នកស្រលាញ់ជានរណា?", "កុហកធំបំផុតដែលអ្នកធ្លាប់និយាយ?",
           "ចំណូលចិត្តសម្ងាត់របស់អ្នកគឺអ្វី?", "ក្តីស្មានដែលអ្នកមិនដែលប្រាប់អ្នកណា?",
           "ការខ្លាចធំបំផុតរបស់អ្នកគឺអ្វី?", "អ្វីជារឿងល្អបំផុតដែលបានកើតឡើងនឹងអ្នកឆ្នាំនេះ?",
           "បើមានពេលមួយថ្ងៃ អ្នកនឹងធ្វើអ្វី?", "អ្វីដែលអ្នកចង់ផ្លាស់ប្តូរនៅក្នុងខ្លួនអ្នក?",
           "ម្ហូបមួយណាដែលអ្នកមិនចង់ញ៉ាំជាដាច់ខាត?", "បទចម្រៀងណាដែលអ្នកច្រៀងម្នាក់ឯង?",
           "អ្វីជាសុបិនដែលអ្នកចង់ឱ្យក្លាយជាការពិត?", "ទីកន្លែងណាដែលអ្នកចង់ទៅបំផុត?",
           "អ្វីដែលអ្នកធ្លាប់ខឹងបំផុត?", "ជំនាញណាដែលអ្នកចង់រៀនបន្ទាប់?",
           "អ្នកធ្លាប់ភ័យខ្លាចអ្វីនៅវ័យកុមារ?"]
TRUTH_FRAME = ["{q}", "សួរ៖ {q}", "សំណួរ Truth: {q}"]

DARE_ACT = ["ផ្ញើសារសំឡេងច្រៀងចម្រៀង ១ ឃ្លា", "ដូរ Profile ជារូបកំប្លែង ១ ម៉ោង",
            "សរសើរមនុស្សម្នាក់ក្នុងក្រុម ៣ ឃ្លា", "ផ្ញើ Sticker ដែលចូលចិត្តបំផុត",
            "និយាយពាក្យ ១ ម៉ាត់ដោយសំឡេងសត្វ", "ផ្ញើរូបមុខកំប្លែងរបស់អ្នក",
            "សរសេរកំណាព្យខ្លី ២ ឃ្លាអំពីក្រុមនេះ", "ផ្ញើរូបអាហារដែលអ្នកញ៉ាំថ្ងៃនេះ",
            "និយាយសារជាភាសាអង់គ្លេស ១ ឃ្លា", "បង្ហាញពីអ្វីដែលអ្នកកំពុងធ្វើឥឡូវ", "ផ្ញើរូបកន្លែងដែលអ្នកនៅ",
            "ច្រៀងបន្ទាត់ទីមួយនៃបទដែលចូលចិត្ត", "សរសេរបញ្ជីអ្វី ៣ យ៉ាងដែលអ្នកមាននៅហោប៉ៅ",
            "ឈរមួយជើងរយៈ ១ នាទី ហើយថតរូប", "ផ្ញើពាក្យស្វាគមន៍សម្រាប់សមាជិកថ្មីម្នាក់"]
DARE_TARGET = ["ក្នុងម៉ោងមួយ", "ឱ្យអ្នកក្រុមទាយ", "បន្ទាប់ពីញ៉ាំ", "ជាមួយស្នាមញញឹម", "ដោយមិនបាត់ចិត្ត",
               "ឱ្យគ្រប់គ្នាឃើញ", "ដោយស្ងប់", "ឱ្យបានលឿន"]

WOULD_OPT = ["មានលុយច្រើនតែគ្មានមិត្ត 💰", "មានមិត្តច្រើនតែគ្មានលុយ 👫", "ហោះបាន ✈️", "មើលមិនឃើញខ្លួន 👻",
             "ញ៉ាំតែមីមួយជីវិត 🍜", "ញ៉ាំតែបាយមួយជីវិត 🍚", "ដើរលឿនជាងគេ 🏃", "ហាត់ច្រៀងជាអ្នកល្បី 🎤",
             "ដឹងអនាគតបាន 🔮", "អានចិត្តគេបាន 🧠", "មានពេលមួយថ្ងៃបន្ថែម ⏰", "ហែលទឹកបានគ្រប់ទីកន្លែង 🌊",
             "ដើរលើទឹកបាន 🌊", "ងាកក្រោយចេញបានពេលលេង 🕹", "ទៅជាសត្វមួយ 🐯", "មានសម្លេងពិរោះជាងគេ 🎶",
             "ហ្គីតាចេះលេងទាំងអស់ 🎸", "ញ៉ាំបានគ្រប់ម្ហូបដោយមិនធាត់ 🍱", "ដេកមិនបានមួយយប់ 😴",
             "ចាំទាំងអស់ 📖", "បំភ្លេចទាំងអស់ 🌫", "បានសម្រាកជារៀងរាល់ថ្ងៃ 🛌", "មានឡានហោះបាន 🚗",
             "ធ្វើការឱ្យតែ ១ ម៉ោងក្នុងមួយថ្ងៃ ⏳", "លេងល្បែងគ្រប់ថ្ងៃ 🎮", "ញ៉ាំកាហ្វេ ៣ កែវក្នុងមួយថ្ងៃ ☕"]

QUOTE_START = ["ជោគជ័យចាប់ផ្តើមពីជំហានតូចមួយ", "កុំបោះបង់ ព្រោះថ្ងៃស្អែកអាចជាថ្ងៃដ៏ល្អ",
               "ការខិតខំជាមេរៀនល្អជាងគេ", "អ្នកដែលរៀនមិនដែលចាញ់", "ភាពស្ងប់ស្ងាត់ផ្តល់កម្លាំងដល់ចិត្ត",
               "ការស្តាប់ល្អជាងការនិយាយច្រើន", "ចិត្តល្អនាំមកនូវសុភមង្គល", "ការកក់ក្តៅចំពោះអ្នកដទៃផ្តល់ផលល្អវិញ", "ថ្ងៃនេះជាឱកាសថ្មី", "ការសម្រេចចិត្តល្អចាប់ផ្តើមពីខ្លួនឯង"]
QUOTE_END = ["ចូរប្រើពេលនេះឱ្យបានល្អ ⏳", "ហើយចងចាំថាអ្នកអាចធ្វើបាន 💪", "ហើយកុំភ្លេចញញឹម 😊",
             "ហើយរក្សាក្តីសង្ឃឹម ☀️", "ហើយផ្តល់ឱកាសឱ្យខ្លួនឯង 🌱", "ហើយដើរទៅមុខដោយទំនុកចិត្ត 🚶",
             "ហើយស្រឡាញ់ខ្លួនឯងដូចគ្រួសារ ❤️", "ហើយធ្វើថ្ងៃនេះឱ្យល្អ 🌸", "ហើយជឿលើខ្លួនឯង 🌟",
             "ហើយខិតខំឱ្យបានរាល់ថ្ងៃ 🔥"]


def roast_text(n):
    return f"{random.choice(ROAST_WHO).format(n=n)} {random.choice(ROAST_TRAIT)} {random.choice(ROAST_TAIL)}"


def compliment_text(n):
    return f"{random.choice(COMP_WHO).format(n=n)} {random.choice(COMP_TRAIT)} {random.choice(COMP_TAIL)}"


def truth_text():
    return random.choice(TRUTH_FRAME).format(q=random.choice(TRUTH_Q))


def dare_text():
    return f"{random.choice(DARE_ACT)} {random.choice(DARE_TARGET)} 🎯"


def would_text():
    a, b = random.sample(WOULD_OPT, 2)
    return f"ជ្រើសរើស៖ {a} ឬ {b}?"


def quote_text():
    return f"{random.choice(QUOTE_START)} {random.choice(QUOTE_END)}"


async def joke(u, c): await u.message.reply_text(random.choice(JOKES))
async def quote(u, c):
    await u.message.reply_text("💬 " + quote_text())


async def fact(u, c): await u.message.reply_text("💡 " + random.choice(FACTS))
async def truth(u, c):
    await u.message.reply_text("🫣 Truth: " + truth_text())


async def dare(u, c):
    await u.message.reply_text("😈 Dare: " + dare_text())


async def wouldyou(u, c):
    await u.message.reply_text("🤔 " + would_text())


def target_name(u):
    r = u.message.reply_to_message
    return (r.from_user.first_name if r else u.effective_user.first_name)


async def roast(u, c):
    await u.message.reply_text(roast_text(target_name(u)))


async def compliment(u, c):
    await u.message.reply_text(compliment_text(target_name(u)))


ANSWER_SECONDS = 120  # អស់ពេលហើយបង្ហាញចម្លើយ


async def set_answer(u, c, ans, kind):
    token = dt.datetime.now().timestamp()
    c.chat_data["answer"] = (str(ans), kind, token)
    c.job_queue.run_once(_timeout_reveal, ANSWER_SECONDS, chat_id=u.effective_chat.id,
                         data={"token": token})


async def _timeout_reveal(ctx: ContextTypes.DEFAULT_TYPE):
    cd = ctx.application.chat_data.get(ctx.job.chat_id, {})
    ans = cd.get("answer")
    if ans and ans[2] == ctx.job.data["token"]:
        cd.pop("answer", None)
        await ctx.bot.send_message(ctx.job.chat_id, f"⏰ អស់ពេលហើយ! ចម្លើយគឺ: {ans[0]}")


async def reveal(u, c):
    ans = c.chat_data.pop("answer", None)
    if not ans:
        return await u.message.reply_text("មិនមានសំណួរដែលកំពុងរង់ចាំចម្លើយទេ")
    await u.message.reply_text(f"🔎 ចម្លើយគឺ: {ans[0]}")


async def riddle(u, c):
    q, a = random.choice(RIDDLES)
    await set_answer(u, c, a, "riddle")
    await u.message.reply_text(f"🧩 {q}\n(ឆ្លើយក្នុងក្រុមបាន!)")


# ---------------------------------------------------------------- [2] daily info
def clean_desc(raw):
    t = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return " ".join(t.split())[:300]


async def rss_full(url, n=4):
    root = ET.fromstring(await get_text(url))
    out = []
    for i in root.findall(".//item")[:n]:
        out.append((i.findtext("title", "").strip(), clean_desc(i.findtext("description", ""))))
    return out


async def digest_lines(url, n=4):
    items = await rss_full(url, n)
    titles = await asyncio.gather(*[to_km(t) for t, _ in items])
    descs = await asyncio.gather(*[to_km(d) if d else asyncio.sleep(0, result="") for _, d in items])
    body = []
    for tk, dk in zip(titles, descs):
        body.append(f"• {tk}")
        if dk:
            body.append(f"  {dk}")
    return body


async def digest_block(title, url, n=4):
    try:
        body = await digest_lines(url, n)
        if AI_KEY and body:
            items = await rss_full(url, n)
            summ = await ai("សង្ខេបព័ត៌មានទាំងនេះជាភាសាខ្មែរ ឱ្យលម្អិតតាមចំណុច មិនដាក់តំណ:\n" +
                            "\n".join(f"{t}: {d}" for t, d in items), system=SYSTEM)
            if summ:
                return [title, "", summ]
        return [title, ""] + body
    except Exception as e:
        print(f"[ព័ត៌មាន] មិនអាចទាញ {url}: {e!r}")
        return [title, "", "មិនអាចទាញព័ត៌មានបានទេ 😢"]


def fit(text, limit=3900):
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


async def send_feed(u, title, url, n=5):
    try:
        items = await rss(url, n)
        titles = await asyncio.gather(*[to_km(t) for t, _ in items])
        await u.message.reply_text(title + "\n\n" + "\n\n".join(f"• {tt}\n{l}" for tt, (_, l) in zip(titles, items)),
                                   disable_web_page_preview=True)
    except Exception:
        await u.message.reply_text("មិនអាចទាញព័ត៌មានបានទេ 😢")


KH_FEEDS = [
            ("Khmer Breaking News", "https://kbn.news/feed")]


async def to_km(text):
    try:
        d = await get_json("https://api.mymemory.translated.net/get", q=text[:450], langpair="en|km")
        return d["responseData"]["translatedText"] or text
    except Exception:
        return text


async def feed_items(url, n=5):
    root = ET.fromstring(await get_text(url))
    out = []
    for it in root.findall(".//item")[:n]:
        title = (it.findtext("title", "") or "").strip()
        desc = html.unescape(re.sub(r"<[^>]+>", "", it.findtext("description", "") or "")).strip()
        out.append((title, desc[:300]))
    return out


async def digest(urls, n=5):
    items = []
    for url in urls:
        try:
            items += await feed_items(url, n)
        except Exception as e:
            print(f"[ព័ត៌មាន] មិនអាចទាញ {url}: {e!r}")
    if not items:
        return "មិនអាចទាញព័ត៌មានបានទេ 😢"
    if AI_KEY:
        prompt = ("សង្ខេបព័ត៌មានទាំងនេះជាភាសាខ្មែរ ជាចំណុចលម្អិត ៥ ចំណុច ពន្យល់ឱ្យច្បាស់ "
                  "(មិនដាក់តំណ ឬ URL):\n" + "\n".join(f"- {t}. {d}" for t, d in items[:12]))
        r = await ai(prompt)
        if r:
            return r
    titles = await asyncio.gather(*[to_km(t) for t, _ in items[:8]])
    descs = await asyncio.gather(*[to_km(d) if d else asyncio.sleep(0, result="") for _, d in items[:8]])
    out = []
    for tt, dd in zip(titles, descs):
        out.append(f"• {tt}" + (f"\n  {dd}" if dd else ""))
    return "\n".join(out)[:3800]


async def news(u, c):
    kh = await digest([url for _, url in KH_FEEDS], 4)
    world = await digest(["https://feeds.bbci.co.uk/news/world/rss.xml"], 5)
    await u.message.reply_text(
        "📰 ព័ត៌មានថ្ងៃនេះ (សង្ខេប)\n\n🇰🇭 ព័ត៌មានខ្មែរ\n" + kh[:1800]
        + "\n\n🌍 ព័ត៌មានអន្តរជាតិ\n" + world[:1800])


async def tech(u, c):
    body = await digest(["https://feeds.bbci.co.uk/news/technology/rss.xml"], 6)
    await u.message.reply_text("💻 ព័ត៌មានបច្ចេកវិទ្យា (សង្ខេប)\n\n" + body[:3900])


SPORT_LEAGUES = [("🏴 Premier League", "eng.1"), ("🇪🇸 La Liga", "esp.1"),
                 ("🇮🇹 Serie A", "ita.1"), ("🇩🇪 Bundesliga", "ger.1"),
                 ("🇫🇷 Ligue 1", "fra.1"), ("🏆 Champions League", "uefa.champions")]


async def sport(u, c):
    body = await digest(["https://feeds.bbci.co.uk/sport/rss.xml"], 6)
    await u.message.reply_text(
        "⚽ ព័ត៌មានកីឡា (សង្ខេប)\n\n" + body[:3300]
        + "\n\n🔗 ព័ត៌មានបន្ថែម និងលទ្ធផល:\n"
          "Soccerway: https://www.soccerway.com/\n"
          "Thscore: https://www.thscore.com/\n"
          "NowGoal: https://www.nowgoal.com/",
        disable_web_page_preview=True)


WAIT_LOC = {}  # ពេលដែលបានស្នើទីតាំង


WTTR_KH = [("thunder", "ផ្គររន្ទះ ⛈"), ("rain", "ភ្លៀង 🌧"), ("drizzle", "ភ្លៀងរលឹម 🌦"),
           ("snow", "ព្រិល ❄️"), ("fog", "អ័ព្ទ 🌫"), ("mist", "អ័ព្ទ 🌫"),
           ("overcast", "ស្រទាប់ពពក ☁️"), ("cloud", "មានពពកខ្លះ ⛅"), ("sunny", "ថ្លា ☀️"),
           ("clear", "ថ្លា ☀️")]


def rain_line(hours):
    """hours = [(HH:MM, probability)] ដែលមានឱកាសភ្លៀងខ្ពស់"""
    if not hours:
        return "☀️ គ្មានភ្លៀងខ្លាំងតាមការព្យាករណ៍ក្នុង ២៤ ម៉ោងខាងមុខ"
    items = ", ".join(f"{kh_num(h)} ({p}%)" for h, p in hours[:4])
    return f"☔ ម៉ោងអាចមានភ្លៀង: {items}"


async def weather_at(lat, lon, name=None):
    if name is None:
        name = await reverse_name(lat, lon)
    base = "https://api.open-meteo.com/v1/forecast"
    try:
        w = await get_json(base, latitude=lat, longitude=lon, timezone="auto",
                           current="temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
                           daily="temperature_2m_max,temperature_2m_min",
                           hourly="precipitation_probability", forecast_days=2)
        cur, d = w["current"], w.get("daily", {})
        desc = WX.get(cur.get("weather_code"), "មិនស្គាល់")
        temp = cur.get("temperature_2m")
        hi, lo = d.get("temperature_2m_max", [None])[0], d.get("temperature_2m_min", [None])[0]
        hum, wind = cur.get("relative_humidity_2m"), cur.get("wind_speed_10m")
        local_now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=w.get("utc_offset_seconds", 0))
        key = local_now.strftime("%Y-%m-%dT%H:00")
        hourly = w.get("hourly", {})
        upcoming = [(t, pr) for t, pr in zip(hourly.get("time", []), hourly.get("precipitation_probability", []))
                    if t >= key][:24]
        wet = [(t[11:16], pr) for t, pr in upcoming if pr is not None and pr >= 40]
        rain = rain_line(wet)
    except Exception as e:
        print(f"[អាកាសធាតុ] Open-Meteo បរាជ័យសម្រាប់ {name}: {e!r}; សាក wttr.in")
        w = await get_json(f"https://wttr.in/{lat},{lon}", format="j1")
        c0 = w["current_condition"][0]
        en = c0["weatherDesc"][0]["value"].lower()
        desc = next((kh for key2, kh in WTTR_KH if key2 in en), en)
        temp = c0.get("temp_C")
        day = (w.get("weather") or [{}])[0]
        hi, lo = day.get("maxtempC"), day.get("mintempC")
        hum, wind = c0.get("humidity"), c0.get("windspeedKmph")
        now_hour = dt.datetime.now(TZ).hour
        wet = []
        for h in day.get("hourly", []):
            hr = int(h["time"]) // 100
            if hr >= now_hour and int(h.get("chanceofrain", 0)) >= 40:
                wet.append((f"{hr:02d}:00", int(h["chanceofrain"])))
        rain = rain_line(wet)
    lines = [f"🌤 អាកាសធាតុ {name}", desc, f"🌡 {temp}°C"]
    if hi is not None and lo is not None:
        lines[2] += f" (ខ្ពស់ {hi}° / ទាប {lo}°)"
    if hum is not None:
        lines.append(f"💧 សំណើម {hum}%  💨 ខ្យល់ {wind} km/h")
    lines.append(rain)
    return "\n".join(lines)


async def weather_text(city="Phnom Penh"):
    # Nominatim (OSM) ស្គាល់ឈ្មោះខ្មែរ ដូច្នេះប្រើមុន; បើរកមិនឃើញ ប្រើ Open-Meteo (អង់គ្លេស)
    lat = lon = None
    try:
        r = await get_json("https://nominatim.openstreetmap.org/search", q=city, format="json",
                           limit=1, **{"accept-language": "km,en"})
        if r:
            lat, lon = float(r[0]["lat"]), float(r[0]["lon"])
    except Exception:
        pass
    if lat is None:
        g = await get_json("https://geocoding-api.open-meteo.com/v1/search", name=city, count=1)
        if not g.get("results"):
            return f"រកមិនឃើញ \"{city}\" ទេ 📍 សាកវាយឈ្មោះខេត្ត ឬផ្ញើទីតាំងដោយ /weather"
        p = g["results"][0]
        lat, lon = p["latitude"], p["longitude"]
    return await weather_at(lat, lon, city)


async def weather(u, c):
    if args_text(c):
        try:
            return await u.message.reply_text(await weather_text(args_text(c)))
        except Exception as e:
            print(f"[អាកាសធាតុ] /weather បរាជ័យ: {e!r}")
            return await u.message.reply_text("មិនអាចទាញអាកាសធាតុបានទេ 😢")
    WAIT_LOC[(u.effective_chat.id, u.effective_user.id)] = dt.datetime.now(dt.timezone.utc)
    await u.message.reply_text(
        "📍 សូមផ្ញើទីតាំងរបស់អ្នកក្នុង ៥ នាទី៖\n"
        "ចុច 📎 → Location → Send Current Location\n"
        "ឬវាយ /weather <ឈ្មោះទីក្រុង> ក៏បាន")


WAIT_SHARE = {}  # (chat_id, user_id) -> ពេលដែលស្នើចែករំលែកទីតាំង


async def share_location_cmd(u, c):
    WAIT_SHARE[(u.effective_chat.id, u.effective_user.id)] = dt.datetime.now(dt.timezone.utc)
    await u.message.reply_text(
        "📍 សូមចែករំលែកទីតាំងរបស់អ្នក ក្នុង ៥ នាទី៖\n"
        "ចុច 📎 → Location → Send Current Location")


async def on_location(u: Update, c: ContextTypes.DEFAULT_TYPE):
    key = (u.effective_chat.id, u.effective_user.id)
    now = dt.datetime.now(dt.timezone.utc)
    w = WAIT_LOC.pop(key, None)
    sh = WAIT_SHARE.pop(key, None)
    loc = u.message.location
    if w and (now - w).total_seconds() <= 300:
        try:
            await u.message.reply_text(await weather_at(loc.latitude, loc.longitude))
        except Exception as e:
            print(f"[អាកាសធាតុ] ទីតាំងបរាជ័យ: {e!r}")
            await u.message.reply_text("មិនអាចទាញអាកាសធាតុបានទេ 😢")
        return
    if sh and (now - sh).total_seconds() <= 300:
        map_url = await short_url(f"https://maps.google.com/?q={loc.latitude:.6f},{loc.longitude:.6f}")
        await u.message.reply_text(
            f"📍 ទីតាំងរបស់ {u.effective_user.first_name}\n"
            f"🗺 ផែនទី៖ {map_url}", disable_web_page_preview=True)


async def exchange(u, c):
    # អត្រាគិតពី ១ ដុល្លារអាមេរិក; API ផ្តល់អត្រាប្រហាក់ប្រហែល និងអាចប្រែប្រួល
    currencies = [("KHR", "រៀលកម្ពុជា"), ("THB", "បាតថៃ"), ("VND", "ដុងវៀតណាម"),
                  ("SGD", "ដុល្លារសិង្ហបុរី"), ("LAK", "គីបឡាវ"),
                  ("MMK", "ចាតមីយ៉ាន់ម៉ា"), ("IDR", "រូពីឥណ្ឌូនេស៊ី")]
    try:
        data = await get_json("https://open.er-api.com/v6/latest/USD")
        rates = data.get("rates", {})
        lines = ["💱 អត្រាប្តូរប្រាក់អន្តរជាតិ", "💵 មូលដ្ឋាន៖ ១ ដុល្លារអាមេរិក (USD)", ""]
        for code, name in currencies:
            if code in rates:
                digits = 0 if code in ("KHR", "VND", "LAK", "MMK", "IDR") else 2
                lines.append(f"• {name} ({code}): {rates[code]:,.{digits}f}")
            else:
                lines.append(f"• {name} ({code}): មិនមានទិន្នន័យ")
        lines += ["", f"🕒 កាលបរិច្ឆេទអត្រា៖ {data.get('time_last_update_utc', 'មិនបញ្ជាក់')}",
                  "⚠️ អត្រាយោងប៉ុណ្ណោះ។ អត្រាប្តូរតាមធនាគារ និងហាងអាចខុសគ្នា។"]
        await u.message.reply_text("\n".join(lines))
    except Exception as e:
        print(f"[ប្តូរប្រាក់] {e!r}")
        await u.message.reply_text("មិនអាចទាញអត្រាប្តូរប្រាក់បានទេ 😢 សូមសាកម្ដងទៀតពេលក្រោយ។")


TAEL_GRAM = 37.8          # 1 តម្លឹង ≈ 37.8 ក្រាម (ប្រហែលស្តង់ដារ tael) - អាចកែបាន
CHI_GRAM = TAEL_GRAM / 10  # 1 តម្លឹង = 10 ជី
HUN_GRAM = CHI_GRAM / 10   # 1 ជី = 10 ហ៊ុន
OZ_GRAM = 31.1035


TROY_G = 31.1035  # 1 troy ounce គិតជាក្រាម
METAL_UNITS = [("1 ក្រាម", 1), ("1 ជី (3.75g)", 3.75), ("1 តម្លឹង (37.5g)", 37.5), ("1 អោន្ស (Troy oz)", TROY_G)]


async def metal_price(sym):
    d = await get_json(f"https://api.gold-api.com/price/{sym}")
    return float(d.get("price") or d.get("priceUsd"))


# ⚠️ ទម្ងន់ឯកតាខ្មែរ (ត្រូវបញ្ជាក់ជាមួយហាងមាស)
HUN_GRAM = 1.875   # ហ៊ុន: សន្មត់ថាពាក់កណ្តាលជី
CHI_GRAM = 3.75    # ជី
TAEL_GRAM = 37.8   # តម្លឹង (tael)
GRAM_PER_OZ = 31.1035
GOLD_UNITS = [("ហ៊ុន", HUN_GRAM), ("ជី", CHI_GRAM), ("តម្លឹង", TAEL_GRAM)]
METALS = [("🥇 មាស", "XAU"), ("⚪ ផ្លាសទីន", "XPT"), ("🥈 ប្រាក់", "XAG")]


async def metal_usd_oz(sym):
    d = await get_json(f"https://api.gold-api.com/price/{sym}")
    return float(d["price"])


async def gold(u, c):
    try:
        khr = (await get_json("https://open.er-api.com/v6/latest/USD"))["rates"]["KHR"]
    except Exception:
        return await u.message.reply_text("មិនអាចទាញអត្រាប្តូរប្រាក់បានទេ 😢")
    out = ["💰 តម្លៃមាស ផ្លាសទីន និងប្រាក់", f"💱 1 USD = {khr:,.0f} រៀល"]
    for label, sym in METALS:
        try:
            oz = await metal_usd_oz(sym)
        except Exception:
            out.append(f"\n{label}: មិនអាចទាញបាន")
            continue
        out.append(f"\n{label} (1 Oz ≈ ${oz:,.2f})")
        for name, g in GOLD_UNITS:
            usd = oz / GRAM_PER_OZ * g
            out.append(f"• {name}: {usd * khr:,.0f} រៀល | ${usd:,.2f}")
    out.append("\n⚠️ តម្លៃប្រហាក់ប្រហែល មិនមែនតម្លៃហាងទេ")
    await u.message.reply_text("\n".join(out))


CRYPTO_INFO = {
    "bitcoin": ("Bitcoin (BTC)", "រូបិយប័ណ្ណឌីជីថលដំបូងបំផុត ច្រើនប្រើជាទុនរក្សាតម្លៃ"),
    "ethereum": ("Ethereum (ETH)", "វេទិកាសម្រាប់កម្មវិធី និងកិច្ចសន្យាស្វ័យប្រវត្តិ (smart contract)"),
    "binancecoin": ("BNB", "Token របស់ Binance ប្រើកាត់ថ្លៃប្រតិបត្តិការ"),
    "solana": ("Solana (SOL)", "blockchain លឿន ថ្លៃទាប សម្រាប់កម្មវិធី និង NFT"),
    "ripple": ("XRP", "ប្រើសម្រាប់ផ្ទេរប្រាក់ឆ្លងដែនឱ្យលឿន"),
}


async def crypto(u, c):
    try:
        d = await get_json("https://api.coingecko.com/api/v3/simple/price",
                           ids=",".join(CRYPTO_INFO), vs_currencies="usd", include_24hr_change="true")
        lines = ["🪙 តម្លៃ Crypto (USD)", ""]
        for key, (name, desc) in CRYPTO_INFO.items():
            if key not in d:
                lines.append(f"• {name}: មិនអាចទាញបាន")
                continue
            v = d[key]
            chg = v.get("usd_24h_change", 0) or 0
            arrow = "🟢 ▲" if chg >= 0 else "🔴 ▼"
            lines.append(f"• {name}: ${v['usd']:,.2f}  {arrow} {chg:+.1f}% (24ម៉ោង)")
            lines.append(f"  ℹ️ {desc}")
        lines += ["", "⚠️ Crypto មានហានិភ័យខ្ពស់ ខ្ញុំមិនមែនជាការណែនាំវិនិយោគទេ"]
        await u.message.reply_text("\n".join(lines))
    except Exception:
        await u.message.reply_text("មិនអាចទាញតម្លៃ Crypto បានទេ 😢")


async def today(u, c):
    try:
        n = dt.datetime.now(TZ)
        d = await get_json(f"https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/{n.month:02d}/{n.day:02d}")
        e = random.choice(d["events"])
        txt = await to_km(e["text"])
        await u.message.reply_text(f"📜 ថ្ងៃនេះក្នុងប្រវត្តិសាស្ត្រ\n{e['year']}: {txt}")
    except Exception:
        await u.message.reply_text("មិនអាចទាញប្រវត្តិសាស្ត្របានទេ 😢")


HOLIDAY_DETAILS = {
    "New Year's Day": "ទិវាចូលឆ្នាំសកល៖ ថ្ងៃចាប់ផ្តើមឆ្នាំថ្មីតាមប្រតិទិនសកល។",
    "Victory over Genocide Day": "ទិវាជ័យជម្នះលើរបបប្រល័យពូជសាសន៍៖ រំឭកការបញ្ចប់របបខ្មែរក្រហម។",
    "International Women's Day": "ទិវានារីអន្តរជាតិ៖ លើកកម្ពស់សិទ្ធិ សមភាព និងសមិទ្ធផលរបស់ស្ត្រី។",
    "Khmer New Year": "ពិធីបុណ្យចូលឆ្នាំថ្មីប្រពៃណីជាតិ៖ ពិធីបុណ្យធំប្រចាំឆ្នាំរបស់ប្រជាជនខ្មែរ។",
    "Labour Day": "ទិវាពលកម្មអន្តរជាតិ៖ រំឭកពីសិទ្ធិ និងសមិទ្ធផលរបស់កម្មករ។",
    "Visak Bochea": "ពិធីបុណ្យវិសាខបូជា៖ រំឭកព្រះពុទ្ធប្រសូត ត្រាស់ដឹង និងបរិនិព្វាន។",
    "Royal Plowing Ceremony": "ព្រះរាជពិធីច្រត់ព្រះនង្គ័ល៖ ពិធីប្រពៃណីទាក់ទងនឹងការចាប់ផ្តើមរដូវធ្វើស្រែ។",
    "Queen Mother's Birthday": "ព្រះរាជពិធីចម្រើនព្រះជន្មព្រះមហាក្សត្រីមាតា។",
    "Constitution Day": "ទិវាប្រកាសរដ្ឋធម្មនុញ្ញ៖ រំឭកការប្រកាសប្រើរដ្ឋធម្មនុញ្ញកម្ពុជា។",
    "Pchum Ben": "ពិធីបុណ្យភ្ជុំបិណ្ឌ៖ ប្រពៃណីឧទ្ទិសកុសលជូនដល់បុព្វការីជន។",
    "Commemoration Day of King's Father": "ទិវាគោរពព្រះវិញ្ញាណក្ខន្ធព្រះបរមរតនកោដ្ឋ។",
    "Coronation Day of the King": "ព្រះរាជពិធីគ្រងរាជ្យ៖ រំឭកព្រះរាជពិធីឡើងគ្រងរាជសម្បត្តិ។",
    "Independence Day": "ទិវាបុណ្យឯករាជ្យជាតិ៖ រំឭកឯករាជ្យភាពរបស់កម្ពុជា។",
    "Water Festival": "ព្រះរាជពិធីបុណ្យអុំទូក បណ្ដែតប្រទីប និងសំពះព្រះខែ។",
    "International Human Rights Day": "ទិវាសិទ្ធិមនុស្សអន្តរជាតិ៖ រំឭកសិទ្ធិ និងសេចក្តីថ្លៃថ្នូររបស់មនុស្សគ្រប់រូប។",
}

async def holiday(u, c):
    year = dt.datetime.now(TZ).year
    if c.args:
        try:
            year = int(c.args[0].translate(KH_ASCII_DIGITS))
            if not 2000 <= year <= 2100:
                raise ValueError
        except ValueError:
            return await u.message.reply_text("ប្រើ៖ /holiday ឬ /holiday ២០២៧ (ឆ្នាំ គ.ស. 2000–2100)")
    try:
        # ប្រើប្រតិទិនថ្ងៃឈប់សម្រាកកម្ពុជា Google Calendar ជំនួស API ដែលមិនមានទិន្នន័យ KH
        ics_url = "https://calendar.google.com/calendar/ical/en.kh%23holiday%40group.v.calendar.google.com/public/basic.ics"
        raw = await get_text(ics_url)
        events, current = [], None
        for line in raw.replace("\r\n ", "").replace("\n ", "").splitlines():
            if line == "BEGIN:VEVENT":
                current = {}
            elif line == "END:VEVENT" and current is not None:
                events.append(current)
                current = None
            elif current is not None and ":" in line:
                key, value = line.split(":", 1)
                key = key.split(";", 1)[0]
                if key in ("DTSTART", "SUMMARY", "DESCRIPTION", "RRULE"):
                    current[key] = value.strip()
        holidays = []
        for event in events:
            start_date = event.get("DTSTART", "")
            if len(start_date) < 8 or not start_date[:8].isdigit():
                continue
            base = dt.date(int(start_date[:4]), int(start_date[4:6]), int(start_date[6:8]))
            rrule = event.get("RRULE", "")
            years = [year] if "FREQ=YEARLY" in rrule and year >= base.year else ([base.year] if base.year == year else [])
            for y in years:
                try:
                    date = base.replace(year=y)
                except ValueError:
                    continue
                if date.year == year:
                    holidays.append((date, event.get("SUMMARY", "ថ្ងៃឈប់សម្រាក"), event.get("DESCRIPTION", "")))
        holidays.sort(key=lambda x: x[0])
        if not holidays:
            raise ValueError("មិនមានថ្ងៃឈប់សម្រាកក្នុងប្រតិទិន")
        today = dt.datetime.now(TZ).date()
        lines = [f"🎌 ថ្ងៃឈប់សម្រាកនៅកម្ពុជា ឆ្នាំ {kh_num(year)}", "📅 រៀបតាមកាលបរិច្ឆេទពីប្រតិទិនថ្ងៃឈប់សម្រាក", ""]
        for date, name, description in holidays:
            detail = next((v for k, v in HOLIDAY_DETAILS.items() if k.lower() in name.lower()),
                          description or "ថ្ងៃបុណ្យ ឬថ្ងៃរំឭកតាមប្រតិទិនកម្ពុជា។")
            status = " ⬅️ ថ្ងៃនេះ" if date == today else (" (កន្លងផុត)" if date < today else "")
            lines.append(f"📌 {kh_num(date.day)}-{kh_num(date.month)}-{kh_num(date.year)} · ថ្ងៃ{KH_DAYS[date.weekday()]}{status}")
            display_name = name if re.search(r"[\u1780-\u17ff]", name) else await to_km(name)
            if detail and not re.search(r"[\u1780-\u17ff]", detail):
                detail = await to_km(detail)
            lines.append(f"• {display_name}")
            lines.append(f"ℹ️ {detail}\n")
        lines.append("⚠️ ប្រតិទិនអនឡាញអាចមានភាពខុសគ្នា។ សូមផ្ទៀងផ្ទាត់ជាមួយប្រកាសថ្ងៃឈប់សម្រាកផ្លូវការរបស់រាជរដ្ឋាភិបាលកម្ពុជា។")
        await u.message.reply_text("\n".join(lines)[:4000])
    except Exception as e:
        print(f"[ថ្ងៃឈប់សម្រាក] {e!r}")
        fixed = sorted(HOLIDAYS_KH.items())
        lines = [f"🎌 ថ្ងៃបុណ្យសំខាន់ៗនៅកម្ពុជា ({kh_num(year)})", ""]
        for md, name in fixed:
            month, day = map(int, md.split("-"))
            date = dt.date(year, month, day)
            lines.append(f"• {kh_num(day)}-{kh_num(month)}-{kh_num(year)} — {name}")
        lines += ["", "⚠️ មិនអាចទាញប្រតិទិនពេញលេញបានទេ។ បញ្ជីនេះមានតែថ្ងៃបុណ្យកាលបរិច្ឆេទថេរដែលបានកំណត់ក្នុងកម្មវិធី។"]
        await u.message.reply_text("\n".join(lines))


async def trend(u, c):
    # ទិន្នន័យ pageviews របស់ Wikimedia មកយឺត 1-3 ថ្ងៃ ដូច្នេះសាកថ្ងៃដែលមានទិន្នន័យរួច
    d, used = None, None
    now = dt.datetime.now(TZ)
    for back in range(2, 8):
        day = now - dt.timedelta(days=back)
        try:
            d = await get_json("https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/"
                               f"all-access/{day.year}/{day.month:02d}/{day.day:02d}")
            used = day
            break
        except Exception as e:
            print(f"[ពេញនិយម] គ្មានទិន្នន័យថ្ងៃ {day:%Y-%m-%d}: {e!r}")
    if not d:
        return await u.message.reply_text("មិនអាចទាញប្រធានបទពេញនិយមបានទេ 😢 សាកម្តងទៀតពេលក្រោយ")
    try:
        arts = [a for a in d["items"][0]["articles"]
                if not a["article"].startswith(("Main_Page", "Special:", "Wikipedia:"))][:10]
        names_en = [a["article"].replace("_", " ") for a in arts]
        names_km = await asyncio.gather(*[to_km(n) for n in names_en])
        lines = [f"🔥 ប្រធានបទកំពុងពេញនិយម (Wikipedia)",
                 f"📅 ថ្ងៃទី {used:%d-%m-%Y} · ចំនួនអ្នកមើល (ឧ. ១០,០០០ = ១០ ពាន់ដង)", ""]
        for i, (a, km, en) in enumerate(zip(arts, names_km, names_en), 1):
            lines.append(f"{i}. {km}")
            lines.append(f"    ({en}) · 👁 {a['views']:,} ដង")
        lines += ["", "ℹ️ ប្រធានបទទាំងនេះជាអ្វីដែលមនុស្សជាច្រើនស្វែងរក ឬអាននៅលើ Wikipedia អង់គ្លេសក្នុងថ្ងៃនោះ"]
        await u.message.reply_text("\n".join(lines))
    except Exception as e:
        print(f"[ពេញនិយម] បរាជ័យក្នុងការអាន: {e!r}")
        await u.message.reply_text("មិនអាចទាញប្រធានបទពេញនិយមបានទេ 😢")


# ---------------------------------------------------------------- [3] games
async def quiz(u, c):
    q, a = random.choice(QUIZ)
    await set_answer(u, c, a, "quiz")
    await u.message.reply_text(f"❓ Quiz: {q}")


async def guess(u, c):
    if "secret" not in c.chat_data:
        c.chat_data["secret"] = random.randint(1, 100)
    if not c.args or not c.args[0].isdigit():
        return await u.message.reply_text("🎯 ខ្ញុំគិតលេខ ១-១០០ ហើយ! វាយ /guess <លេខ>")
    g, s = int(c.args[0]), c.chat_data["secret"]
    if g == s:
        add_score(u.effective_chat.id, u.effective_user, 3)
        c.chat_data.pop("secret")
        await u.message.reply_text(f"🎉 ត្រូវហើយ! លេខគឺ {s} (+3 ពិន្ទុ)")
    else:
        await u.message.reply_text("⬆️ ធំជាងនេះ" if g < s else "⬇️ តូចជាងនេះ")


async def dice(u, c): await u.message.reply_dice()
async def coin(u, c): await u.message.reply_text(random.choice(["🪙 ក្បាល", "🪙 កន្ទុយ"]))


async def rps(u, c):
    m = {"rock": "ថ្ម", "paper": "ក្រដាស", "scissors": "កន្ត្រៃ", "ថ្ម": "ថ្ម", "ក្រដាស": "ក្រដាស", "កន្ត្រៃ": "កន្ត្រៃ"}
    me = m.get(args_text(c).lower())
    if not me:
        return await u.message.reply_text("ប្រើ /rps ថ្ម | កន្ត្រៃ | ក្រដាស")
    bot = random.choice(["ថ្ម", "ក្រដាស", "កន្ត្រៃ"])
    win = {("ថ្ម", "កន្ត្រៃ"), ("កន្ត្រៃ", "ក្រដាស"), ("ក្រដាស", "ថ្ម")}
    if me == bot:
        res = "ស្មើគ្នា 🤝"
    elif (me, bot) in win:
        res = "អ្នកឈ្នះ! 🎉"
        add_score(u.effective_chat.id, u.effective_user)
    else:
        res = "Koval ឈ្នះ 😎"
    await u.message.reply_text(f"អ្នក: {me} | Koval: {bot}\n{res}")


async def wordgame(u, c):
    w = random.choice(WORDS)
    s = "".join(random.sample(w, len(w)))
    await set_answer(u, c, w, "word")
    await u.message.reply_text(f"🔤 តម្រៀបអក្សរឱ្យត្រូវ: {s}")


async def math_game(u, c):
    a, b = random.randint(10, 99), random.randint(2, 20)
    op = random.choice(["+", "-", "x"])
    r = a + b if op == "+" else a - b if op == "-" else a * b
    await set_answer(u, c, str(r), "math")
    await u.message.reply_text(f"🧮 {a} {op} {b} = ?")


async def story(u, c):
    st = c.chat_data.setdefault("story", [])
    t = args_text(c)
    if t == "reset":
        st.clear()
        return await u.message.reply_text("🗑 លុបរឿងហើយ")
    if t:
        st.append(t)
    await u.message.reply_text("📖 " + (" ".join(st) if st else "រឿងនៅទទេ! វាយ /story <ប្រយោគ> ដើម្បីចាប់ផ្តើម"))


POLL_GUIDE = (
    "📊 របៀបប្រើ /poll\n"
    "/poll សំណួរ | ជម្រើស១ | ជម្រើស២ | ...\n\n"
    "ឧទាហរណ៍:\n"
    "/poll ចូលចិត្តផ្លែឈើអ្វី? | ស្វាយ | ចេក | ម្នាស់\n\n"
    "ជម្រើសបន្ថែម (ដាក់មុនសំណួរ):\n"
    "-m  ➜ ជ្រើសបានច្រើនចម្លើយ\n"
    "-a  ➜ បោះឆ្នោតមិនបង្ហាញឈ្មោះ\n"
    "ឧទាហរណ៍: /poll -a -m ចង់ញ៉ាំអ្វី? | ភ្លាយ | ខ្លួច\n\n"
    "ដែនកំណត់: សំណួរ ≤ ៣០០ តួ, ជម្រើស ២–១០, ជម្រើសនីមួយៗ ≤ ១០០ តួ"
)


async def poll(u, c):
    raw = args_text(c)
    if not raw:
        return await u.message.reply_text(POLL_GUIDE)
    multi = anon = False
    while raw.startswith("-"):
        flag, _, raw = raw.partition(" ")
        raw = raw.strip()
        if flag == "-m":
            multi = True
        elif flag == "-a":
            anon = True
        else:
            return await u.message.reply_text(f"❌ មិនស្គាល់ជម្រើស {flag}\n\n" + POLL_GUIDE)
    parts = [x.strip() for x in raw.split("|") if x.strip()]
    if len(parts) < 3:
        return await u.message.reply_text("❌ ត្រូវមានសំណួរ និងយ៉ាងហោចណាស់ ២ ជម្រើស\n\n" + POLL_GUIDE)
    q, opts = parts[0], parts[1:]
    if len(q) > 300:
        return await u.message.reply_text("❌ សំណួរវែងពេក (អតិបរមា ៣០០ តួ)")
    if len(opts) > 10:
        return await u.message.reply_text("❌ ជម្រើសច្រើនពេក (អតិបរមា ១០)")
    if any(len(o) > 100 for o in opts):
        return await u.message.reply_text("❌ ជម្រើសមួយវែងពេក (អតិបរមា ១០០ តួ)")
    await u.effective_chat.send_poll(q, opts, is_anonymous=anon, allows_multiple_answers=multi)


async def rank(u, c):
    s = DATA["scores"].get(str(u.effective_chat.id), {})
    top = sorted(s.values(), key=lambda x: -x["pts"])[:10]
    if not top:
        return await u.message.reply_text("មិនទាន់មានពិន្ទុទេ! សាកលេង /quiz /math 🎮")
    medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
    await u.message.reply_text("🏆 ចំណាត់ថ្នាក់\n" + "\n".join(f"{medals[i]} {x['name']}: {x['pts']}" for i, x in enumerate(top)))


# ---------------------------------------------------------------- [4] tools
def detect_lang(t):
    if any("\u1780" <= ch <= "\u17ff" for ch in t):
        return "km"
    if any("\u0e00" <= ch <= "\u0e7f" for ch in t):
        return "th"
    return "en"


async def _mymemory(text, src, dst):
    d = await get_json("https://api.mymemory.translated.net/get", q=text, langpair=f"{src}|{dst}")
    return d["responseData"]["translatedText"]


async def translate(u, c):
    # /translate <អត្ថបទ>            -> ខ្មែរ/ថៃ ទៅអង់គ្លេស, អង់គ្លេសទៅខ្មែរ
    # /translate th <អត្ថបទ>        -> អង់គ្លេស ទៅថៃ (ឬ km / en)
    args = list(c.args)
    target = None
    if args and args[0].lower() in ("km", "th", "en"):
        target = args.pop(0).lower()
    t = " ".join(args).strip() or (u.message.reply_to_message.text if u.message.reply_to_message else "")
    if not t:
        return await u.message.reply_text(
            "ប្រើ៖\n/translate <អត្ថបទ> (អង់គ្លេស ➜ ខ្មែរ, ខ្មែរ/ថៃ ➜ អង់គ្លេស)\n"
            "/translate th <អត្ថបទ> (អង់គ្លេស ➜ ថៃ)\n"
            "ឬ reply សារណាមួយ រួចវាយ /translate")
    src = detect_lang(t)
    if target is None:
        target = "en" if src != "en" else "km"
    if src == target:
        return await u.message.reply_text("ភាសាដើម និងភាសាគោលដៅដូចគ្នា ✏️")
    try:
        d = await get_json("https://api.mymemory.translated.net/get", q=t, langpair=f"{src}|{target}")
        out = d["responseData"]["translatedText"]
        names = {"km": "ខ្មែរ", "th": "ថៃ", "en": "អង់គ្លេស"}
        await u.message.reply_text(f"🌐 {names[src]} ➜ {names[target]}\n{out}")
    except Exception:
        await u.message.reply_text("បកប្រែមិនបានទេ 😢")


async def define(u, c):
    w = args_text(c)
    if not w:
        return await u.message.reply_text("ប្រើ /define <word>")
    try:
        d = await get_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{w}")
        m = d[0]["meanings"][0]
        await u.message.reply_text(f"📘 {w} ({m['partOfSpeech']})\n{m['definitions'][0]['definition']}")
    except Exception:
        await u.message.reply_text("រកមិនឃើញន័យពាក្យនេះទេ")


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.Mod: operator.mod}


def safe_eval(n):
    if isinstance(n, ast.Expression):
        return safe_eval(n.body)
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in OPS:
        l, r = safe_eval(n.left), safe_eval(n.right)
        if isinstance(n.op, ast.Pow) and abs(r) > 100:
            raise ValueError
        return OPS[type(n.op)](l, r)
    if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
        return OPS[type(n.op)](safe_eval(n.operand))
    raise ValueError


async def calc(u, c):
    try:
        r = safe_eval(ast.parse(args_text(c).replace("x", "*").replace("^", "**"), mode="eval"))
        await u.message.reply_text(f"🧮 = {r:,}")
    except Exception:
        await u.message.reply_text("ប្រើ /calc 12*(3+4)")


async def convert(u, c):
    usage = ("ប្រើ៖ /convert <ចំនួន> <ពី> <ទៅ>\n"
             "ឧទាហរណ៍: /convert 10 USD KHR  |  /convert 10,000 KHR USD\n"
             "ឬឯកតា: /convert 5 km mi")
    if len(c.args) != 3:
        return await u.message.reply_text(usage)
    try:
        v = float(c.args[0].replace(",", ""))
    except ValueError:
        return await u.message.reply_text(usage)
    a, b = c.args[1].upper(), c.args[2].upper()
    units = {("KM", "MI"): 0.621371, ("MI", "KM"): 1.609344, ("KG", "LB"): 2.204623,
             ("LB", "KG"): 0.453592, ("M", "FT"): 3.28084, ("FT", "M"): 0.3048}
    if (a, b) in units:
        return await u.message.reply_text(f"📐 {v:,g} {a} = {v * units[(a, b)]:,.2f} {b}")
    if (a, b) == ("C", "F"):
        return await u.message.reply_text(f"🌡 {v:,g}°C = {v * 9 / 5 + 32:,.1f}°F")
    if (a, b) == ("F", "C"):
        return await u.message.reply_text(f"🌡 {v:,g}°F = {(v - 32) * 5 / 9:,.1f}°C")
    try:
        rates = (await get_json("https://open.er-api.com/v6/latest/USD"))["rates"]
    except Exception:
        return await u.message.reply_text("មិនអាចទាញអត្រាប្តូរប្រាក់បានទេ 😢")
    if a not in rates or b not in rates:
        return await u.message.reply_text(f"រកមិនឃើញរូបិយប័ណ្ណ {a} ឬ {b} ទេ\n\n" + usage)
    res = v / rates[a] * rates[b]
    dec = 0 if b in ("KHR", "VND", "JPY", "IDR", "MMK") else 2
    await u.message.reply_text(f"💱 {v:,.{0 if v == int(v) else 2}f} {a} = {res:,.{dec}f} {b}")


async def _fire(ctx: ContextTypes.DEFAULT_TYPE):
    await ctx.bot.send_message(ctx.job.chat_id, ctx.job.data)


async def remind(u, c):
    try:
        mins = float(c.args[0])
        text = " ".join(c.args[1:]) or "ដល់ពេលហើយ!"
        c.job_queue.run_once(_fire, mins * 60, chat_id=u.effective_chat.id,
                             data=f"⏰ {u.effective_user.first_name}: {text}")
        await u.message.reply_text(f"✅ នឹងរំលឹកក្នុង {mins:g} នាទី")
    except Exception:
        await u.message.reply_text("ប្រើ /remind <នាទី> <អត្ថបទ>")


async def timer(u, c):
    try:
        s = int(c.args[0])
        c.job_queue.run_once(_fire, s, chat_id=u.effective_chat.id, data="⏳ អស់ម៉ោងហើយ! 🔔")
        await u.message.reply_text(f"⏳ ចាប់ផ្តើមរាប់ថយក្រោយ {s} វិនាទី")
    except Exception:
        await u.message.reply_text("ប្រើ /timer <វិនាទី>")


async def time_cmd(u, c):
    raw = args_text(c) or "cambodia"
    try:
        z = ZoneInfo(TZ_ALIAS.get(raw.lower(), raw))
        await u.message.reply_text(f"🕒 {dt.datetime.now(z):%Y-%m-%d %H:%M:%S} ({z.key})")
    except Exception:
        await u.message.reply_text("ប្រើ /time cambodia | japan | usa | Europe/London")


async def summary(u, c):
    h = HISTORY.get(u.effective_chat.id, [])
    if len(h) < 5:
        return await u.message.reply_text("សារមិនទាន់គ្រប់គ្រាន់សម្រាប់សង្ខេប")
    r = await ai("សង្ខេបការសន្ទនានេះជា ៣-៥ ចំណុច:\n" + "\n".join(h[-60:]))
    await u.message.reply_text(r or f"📝 មានសារ {len(h)} ក្នុងអង្គចងចាំ (ត្រូវការ ANTHROPIC_API_KEY ដើម្បីសង្ខេប)")


async def short_url(long):
    try:
        async with httpx.AsyncClient(timeout=10) as cl:
            r = await cl.get("https://tinyurl.com/api-create.php", params={"url": long}, headers=HEADERS)
            r.raise_for_status()
            t = r.text.strip()
            return t if t.startswith("http") else long
    except Exception:
        return long


async def wiki_results(lang, q, n=3):
    out = []
    d = await get_json(f"https://{lang}.wikipedia.org/w/api.php", action="query", list="search",
                       srsearch=q, format="json", srlimit=n)
    for r in d.get("query", {}).get("search", []):
        title = r["title"]
        slug = title.replace(" ", "_")
        extract = ""
        try:
            sm = await get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{url_quote(slug)}")
            extract = (sm.get("extract") or "").strip()
        except Exception:
            pass
        if len(extract) > 200:
            extract = extract[:200].rstrip() + "…"
        out.append((title, extract, f"https://{lang}.wikipedia.org/wiki/{url_quote(slug)}"))
    return out


async def search(u, c):
    q = args_text(c)
    if not q:
        return await u.message.reply_text("ប្រើ៖ /search <ពាក្យ>\nឧទាហរណ៍: /search អង្គរវត្ត")
    try:
        results = await wiki_results("km", q)
        lang = "ខ្មែរ"
        if not results:
            results = await wiki_results("en", q)
            lang = "អង់គ្លេស"
    except Exception:
        results, lang = [], ""
    lines = [f"🔎 លទ្ធផលស្វែងរក: {q}", ""]
    if results:
        lines.append(f"📚 Wikipedia {lang}:")
        for title, extract, link in results:
            lines.append(f"• {title}")
            if extract:
                lines.append(f"  {extract}")
            lines.append(f"  🔗 {await short_url(link)}")
    else:
        lines.append("📚 មិនមានលទ្ធផល Wikipedia")
    lines += ["", f"🌐 Google: {await short_url('https://www.google.com/search?q=' + url_quote(q))}"]
    await u.message.reply_text("\n".join(lines), disable_web_page_preview=True)


async def ask(u, c):
    q = args_text(c) or (u.message.reply_to_message.text if u.message.reply_to_message else "")
    if not q:
        link = await short_url("https://www.google.com/")
        return await u.message.reply_text(f"ប្រើ៖ /ask សំណួររបស់អ្នក\n🔎 Google៖ {link}",
                                          disable_web_page_preview=True)
    await u.effective_chat.send_action("typing")
    r = await ai(q)
    if r:
        await u.message.reply_text(f"💬 {r}")
    else:
        link = await short_url("https://www.google.com/search?q=" + url_quote(q))
        await u.message.reply_text(f"🤖 មិនអាចទទួលចម្លើយពី AI បានទេ។\n🔎 ស្វែងរក៖ {link}",
                                   disable_web_page_preview=True)


# ---------------------------------------------------------------- [5] group mgmt
async def rules(u, c):
    cid = str(u.effective_chat.id)
    if c.args and await is_admin(u, c):
        DATA["rules"][cid] = args_text(c)
        save()
        return await u.message.reply_text("✅ បានកំណត់ច្បាប់ក្រុម")
    await u.message.reply_text("📜 ច្បាប់ក្រុម\n" + DATA["rules"].get(
        cid, "១. គោរពគ្នា\n២. មិនផ្សាយមិនពិត\n៣. មិន Spam\n(admin: /rules <អត្ថបទ> ដើម្បីកែ)"))


async def welcome(u, c):
    if c.args and await is_admin(u, c):
        DATA["welcome"][str(u.effective_chat.id)] = args_text(c)
        save()
        return await u.message.reply_text("✅ បានកំណត់សារស្វាគមន៍ (ប្រើ {name} ជាឈ្មោះ)")
    await u.message.reply_text(DATA["welcome"].get(str(u.effective_chat.id), "សារ: សូមស្វាគមន៍ {name}! 🎉"))


async def on_new_member(u, c):
    if any(m.id == c.bot.id for m in u.message.new_chat_members):
        cid = str(u.effective_chat.id)
        DATA["daily"][cid] = True
        DATA.get("daily_off", {}).pop(cid, None)
        save()
    t = DATA["welcome"].get(str(u.effective_chat.id), "សូមស្វាគមន៍ {name} មកកាន់ក្រុម! 🎉 វាយ /rules មើលច្បាប់")
    for m in u.message.new_chat_members:
        if not m.is_bot:
            await u.message.reply_text(t.replace("{name}", m.first_name))


async def birthday(u, c):
    cid = str(u.effective_chat.id)
    b = DATA["birthdays"].setdefault(cid, {})
    if c.args:
        try:
            d, m = args_text(c).split("-")
            dt.date(2000, int(m), int(d))
            b[str(u.effective_user.id)] = {"name": u.effective_user.first_name, "date": f"{int(d):02d}-{int(m):02d}"}
            save()
            return await u.message.reply_text("🎂 បានកត់ត្រាថ្ងៃកំណើតរបស់អ្នក!")
        except Exception:
            return await u.message.reply_text("ប្រើ /birthday DD-MM (ឧ. /birthday 15-04)")
    await u.message.reply_text("🎂 ថ្ងៃកំណើតសមាជិក\n" + ("\n".join(f"• {v['name']}: {v['date']}" for v in b.values())
                                                     or "មិនទាន់មាន! វាយ /birthday DD-MM"))


async def admin_list(u, c):
    a = await c.bot.get_chat_administrators(u.effective_chat.id)
    await u.message.reply_text("👮 អ្នកគ្រប់គ្រង\n" + "\n".join(
        f"• {x.user.first_name}" + (f" (@{x.user.username})" if x.user.username else "") for x in a if not x.user.is_bot))


async def report(u, c):
    r = u.message.reply_to_message
    if not r:
        return await u.message.reply_text("Reply សារដែលចង់រាយការណ៍ រួចវាយ /report")
    a = await c.bot.get_chat_administrators(u.effective_chat.id)
    tags = " ".join(f"@{x.user.username}" for x in a if x.user.username and not x.user.is_bot)
    await r.reply_text(f"🚨 សារនេះត្រូវបានរាយការណ៍ {tags}")


async def warn(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    r = u.message.reply_to_message
    if not r:
        return await u.message.reply_text("Reply សមាជិកដែលចង់ព្រមាន")
    k = f"{u.effective_chat.id}:{r.from_user.id}"
    DATA["warns"][k] = DATA["warns"].get(k, 0) + 1
    save()
    n = DATA["warns"][k]
    await u.message.reply_text(f"⚠️ {r.from_user.first_name} ត្រូវបានព្រមាន ({n}/3)")
    if n >= 3:
        DATA["warns"][k] = 0
        save()
        await c.bot.restrict_chat_member(u.effective_chat.id, r.from_user.id,
                                         ChatPermissions(can_send_messages=False),
                                         until_date=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))
        await u.message.reply_text("🔇 បិទសំឡេង ១ ម៉ោង (ព្រមាន ៣ ដង)")


async def mute(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    r = u.message.reply_to_message
    if not r:
        return await u.message.reply_text("Reply សមាជិក រួចវាយ /mute <នាទី>")
    mins = int(c.args[0]) if c.args and c.args[0].isdigit() else 10
    try:
        await c.bot.restrict_chat_member(u.effective_chat.id, r.from_user.id,
                                         ChatPermissions(can_send_messages=False),
                                         until_date=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=mins))
        await u.message.reply_text(f"🔇 {r.from_user.first_name} ត្រូវបានបិទសំឡេង {mins} នាទី")
    except Exception:
        await u.message.reply_text("ធ្វើមិនបាន (Bot ត្រូវតែជា admin)")


async def stats(u, c):
    s = DATA["stats"].get(str(u.effective_chat.id), {})
    top = sorted(s.values(), key=lambda x: -x["n"])[:5]
    total = sum(x["n"] for x in s.values())
    await u.message.reply_text(f"📊 ស្ថិតិក្រុម\nសារសរុប: {total}\nសមាជិកសកម្ម: {len(s)}\n\nTop 5:\n" +
                               "\n".join(f"{i+1}. {x['name']}: {x['n']}" for i, x in enumerate(top)))


GREETINGS = ["☀️ សួស្តីពេលព្រឹកមិត្តទាំងអស់!", "🌤 អរុណសួស្តីមិត្តៗក្នុងក្រុម!",
             "🌞 សួស្តីពេលព្រឹកដ៏ស្រស់ស្អាត!", "🌅 អរុណសួស្តីសមាជិកទាំងអស់!",
             "🌻 សួស្តីពេលព្រឹកមិត្តល្អៗ!", "🐓 ព្រឹកនេះស្រស់ស្អាតណាស់ សួស្តីមិត្តទាំងអស់!",
             "🌈 អរុណសួស្តីដល់គ្រប់គ្នា!"]
BLESSINGS = ["ជូនពរឱ្យមានសុខភាពល្អ សុភមង្គល និងជោគជ័យគ្រប់ការងារ 🙏",
             "ជូនពរឱ្យមានថ្ងៃដ៏ល្អ និងចិត្តស្រស់ថ្លា 💫",
             "ជូនពរឱ្យរាល់ការងារទទួលបានជោគជ័យ 🌟",
             "ជូនពរឱ្យគ្រួសារ និងមិត្តភក្តិមានសុខភាពល្អ ❤️",
             "ជូនពរឱ្យមានប្រាក់ចំណូលល្អ និងសេចក្តីសុខ 🍀",
             "ជូនពរឱ្យមានថ្ងៃដ៏សប្បាយ និងសុខសាន្ត ☀️",
             "ជូនពរឱ្យរាល់ហេតុការណ៍ប្រែទៅជាល្អ 🌸"]


async def build_daily(chat_id):
    doy = dt.datetime.now(TZ).timetuple().tm_yday
    g = GREETINGS[doy % len(GREETINGS)]
    b = BLESSINGS[doy % len(BLESSINGS)]
    parts = [g, "សូមស្វាគមន៍សមាជិកទាំងអស់ 🎉 " + b, "", "💬 " + random.choice(QUOTES)]
    try:
        parts.append("\n" + await weather_text())
    except Exception:
        pass
    try:
        items = await rss("https://feeds.bbci.co.uk/news/world/rss.xml", 3)
        titles = await asyncio.gather(*[to_km(t) for t, _ in items])
        parts.append("\n📰 ព័ត៌មាន\n" + "\n".join(f"• {t}" for t in titles))
    except Exception:
        pass
    today_s = dt.datetime.now(TZ).strftime("%d-%m")
    bd = [v["name"] for v in DATA["birthdays"].get(str(chat_id), {}).values() if v["date"] == today_s]
    if bd:
        parts.append("\n🎂 ជូនពរថ្ងៃកំណើត: " + ", ".join(bd) + " 🎉")
    return "\n".join(parts)


async def daily_job(ctx: ContextTypes.DEFAULT_TYPE):
    # ក្រុមពី koval_data.json + ក្រុមពី Variables DAILY_CHAT_IDS (ទប់ការបាត់ពេល Redeploy)
    env_ids = {x.strip() for x in os.getenv("DAILY_CHAT_IDS", "").split(",") if x.strip()}
    off = DATA.get("daily_off", {})
    ids = (set(DATA["daily"]) | env_ids) - set(off)
    print(f"[ថ្ងៃប្រចាំថ្ងៃ] កំពុងផ្ញើទៅ {len(ids)} ក្រុម")
    for cid in ids:
        try:
            await ctx.bot.send_message(int(cid), await build_daily(cid))
        except Exception as e:
            print(f"[ថ្ងៃប្រចាំថ្ងៃ] បរាជ័យសម្រាប់ក្រុម {cid}: {e!r}")


async def daily(u, c):
    cid = str(u.effective_chat.id)
    a = args_text(c).lower()
    if a in ("on", "off") and await is_admin(u, c):
        off = DATA.setdefault("daily_off", {})
        if a == "on":
            DATA["daily"][cid] = True
            off.pop(cid, None)
        else:
            DATA["daily"].pop(cid, None)
            off[cid] = True
        save()
        return await u.message.reply_text(f"✅ សេចក្តីសង្ខេបម៉ោង ៧ ព្រឹក: {a.upper()}")
    await u.message.reply_text(await build_daily(cid))


# ---------------------------------------------------------------- [7] international stocks
STOCKS = [
    ("^GSPC", "S&P 500 (សន្ទស្សន៍)", "ដំណើរការទីផ្សារអាមេរិក"),
    ("AAPL", "Apple", "ផលិតផលអេឡិចត្រូនិច"), ("MSFT", "Microsoft", "កម្មវិធីកុំព្យូទ័រ"),
    ("NVDA", "NVIDIA", "ឈីបកុំព្យូទ័រ AI"), ("GOOGL", "Google", "អ៊ីនធឺណិត"),
    ("AMZN", "Amazon", "ពាណិជ្ជកម្មអនឡាញ"), ("META", "Meta (Facebook)", "បណ្តាញសង្គម"),
    ("TSLA", "Tesla", "រថយន្តអគ្គិសនី"), ("AVGO", "Broadcom", "ឈីប និងបណ្តាញ"),
    ("TSM", "TSMC", "ផលិតឈីប"), ("JPM", "JPMorgan", "ធនាគារ"),
    ("V", "Visa", "ការទូទាត់ប្រាក់"), ("MA", "Mastercard", "ការទូទាត់ប្រាក់"),
    ("BRK.B", "Berkshire Hathaway", "វិនិយោគ"), ("WMT", "Walmart", "លក់រាយ"),
    ("COST", "Costco", "លក់រាយ"), ("JNJ", "Johnson & Johnson", "ឱសថ និងសុខភាព"),
    ("UNH", "UnitedHealth", "ធានារ៉ាប់រងសុខភាព"), ("XOM", "ExxonMobil", "ប្រេងឥន្ធនៈ"),
    ("PG", "Procter & Gamble", "ផលិតផលប្រើប្រាស់"), ("KO", "Coca-Cola", "ភេសជ្ជៈ"),
    ("PEP", "PepsiCo", "ភេសជ្ជៈ និងអាហារ"), ("NFLX", "Netflix", "កម្មវិធីកម្សាន្ត"),
    ("DIS", "Disney", "កម្សាន្ត"), ("AMD", "AMD", "ឈីបកុំព្យូទ័រ"),
    ("INTC", "Intel", "ឈីបកុំព្យូទ័រ"),
    ("CL=F", "ប្រេងឆៅ WTI", "តម្លៃប្រេងពិភពលោក"),
]


async def yahoo_quote(sym):
    d = await get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                       range="1d", interval="1d")
    meta = d["chart"]["result"][0]["meta"]
    price = float(meta["regularMarketPrice"])
    prev = float(meta.get("chartPreviousClose") or meta.get("previousClose"))
    return price, (price - prev) / prev * 100


async def finnhub_quote(sym):
    d = await get_json("https://finnhub.io/api/v1/quote", symbol=sym, token=FINNHUB_KEY)
    if not d.get("c"):
        raise ValueError("no price")
    return float(d["c"]), float(d["dp"])


async def quote_any(sym):
    if sym.startswith("^") or sym == "CL=F":  # Finnhub មិនមានសន្ទស្សន៍ ឬប្រេង
        return await yahoo_quote(sym)
    if not FINNHUB_KEY:
        raise ValueError("FINNHUB_KEY missing")
    return await finnhub_quote(sym)


async def stock(u, c):
    wanted = args_text(c).lower()
    items = STOCKS
    if wanted:
        items = [x for x in STOCKS if wanted in x[0].lower() or wanted in x[1].lower()]
        if not items:
            return await u.message.reply_text("ប្រើ /stock ឬ /stock aapl | nvda | tsla | ^gspc | cl=f ...")
    lines = ["📈 តម្លៃភាគហ៊ុនអន្តរជាតិ និង S&P 500 (USD)", ""]
    for sym, name, sector in items:
        try:
            price, pct = await quote_any(sym)
        except Exception:
            lines.append(f"• {name}: មិនអាចទាញបាន")
            continue
        arrow = "🟢 ▲" if pct >= 0 else "🔴 ▼"
        lines.append(f"• {name} ({sym}) — {sector}\n  ${price:,.2f}  {arrow} {pct:+.2f}%")
    lines += ["", "ℹ️ ភាគហ៊ុនពី Finnhub, S&P 500 និងប្រេងពី Yahoo (ឥតគិតថ្លៃ)",
              "% គិតពីតម្លៃបិទម្សិលមិញ ហើយអាចយឺតជាងការពិត"]
    await u.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- [8] fixtures (3 days ahead)
# ---------------------------------------------------------------- [9] Khmer calendar
KH_MONTHS = ["មករា", "កុម្ភៈ", "មីនា", "មេសា", "ឧសភា", "មិថុនា",
             "កក្កដា", "សីហា", "កញ្ញា", "តុលា", "វិច្ឆិកា", "ធ្នូ"]
KH_DAYS = ["ចន្ទ", "អង្គារ", "ពុធ", "ព្រហស្បតិ៍", "សុក្រ", "សៅរ៍", "អាទិត្យ"]
KH_DIGITS = str.maketrans("0123456789", "០១២៣៤៥៦៧៨៩")
KH_ASCII_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")


def kh_num(n):
    return str(n).translate(KH_DIGITS)


def kh_date_text(d):
    be = d.year + 543
    return (f"ថ្ងៃ{KH_DAYS[d.weekday()]} ទី{kh_num(d.day)} ខែ{KH_MONTHS[d.month - 1]} "
            f"ឆ្នាំ{kh_num(d.year)} (គ.ស.)\nព.ស. {kh_num(be)}")


SYNODIC_DAYS = 29.530588853
MOON_REF = dt.datetime(2000, 1, 6, 18, 14, tzinfo=dt.timezone.utc)  # ថ្ងៃព្រះចន្ទថ្មីយោង


def lunar_text(when):
    """ប្រហាក់ប្រហែល: គណនាពីអាយុព្រះចន្ទ (ខុសបានប្រហែល ១ ថ្ងៃពីប្រតិទិនផ្លូវការ)"""
    age = ((when - MOON_REF).total_seconds() / 86400) % SYNODIC_DAYS
    day = int(age) + 1
    if day <= 15:
        label = f"{kh_num(day)} កើត"
        if day == 15:
            label += " (ថ្ងៃពេញបូណ៌មី)"
    else:
        label = f"{kh_num(day - 15)} រោច"
        if day == 30:
            label += " (ថ្ងៃអមាវាស្យា)"
    return label


async def calendar_cmd(u, c):
    raw = args_text(c).replace("/", "-")
    if raw:
        try:
            d = dt.datetime.strptime(raw, "%d-%m-%Y").date()
        except ValueError:
            return await u.message.reply_text("ប្រើ៖ /calendar ឬ /calendar ថ្ងៃ-ខែ-ឆ្នាំ\nឧ. /calendar 15-04-2027")
    else:
        d = dt.datetime.now(TZ).date()
    moon = lunar_text(dt.datetime.combine(d, dt.time(12), TZ).astimezone(dt.timezone.utc))
    day_names = ["ចន្ទ", "អង្គារ", "ពុធ", "ព្រហស្បតិ៍", "សុក្រ", "សៅរ៍", "អាទិត្យ"]
    iso = d.isocalendar()
    year_start = dt.date(d.year, 1, 1)
    year_end = dt.date(d.year, 12, 31)
    next_new_year = dt.date(d.year, 4, 13)
    if next_new_year < d:
        next_new_year = dt.date(d.year + 1, 4, 13)
    holiday_name = HOLIDAYS_KH.get(d.strftime("%m-%d"))
    lines = ["🗓 ប្រតិទិនប្រចាំថ្ងៃ", "━━━━━━━━━━━━━━",
             f"📅 ថ្ងៃ{day_names[d.weekday()]} ទី{kh_num(d.day)} ខែ{KH_MONTHS[d.month-1]} ឆ្នាំ{kh_num(d.year)}",
             f"🪷 ពុទ្ធសករាជ៖ {kh_num(d.year + 543)}", f"🌙 ចន្ទគតិ (ប្រហាក់ប្រហែល)៖ {moon}",
             "", "📊 ព័ត៌មានប្រតិទិន", f"• ថ្ងៃទី {kh_num(d.timetuple().tm_yday)} នៃឆ្នាំ",
             f"• សប្តាហ៍ទី {kh_num(iso.week)} នៃឆ្នាំ", f"• ត្រីមាសទី {kh_num((d.month-1)//3+1)}",
             f"• ចំនួនថ្ងៃក្នុងខែ៖ {kh_num((dt.date(d.year + (d.month==12), 1 if d.month==12 else d.month+1, 1)-dt.timedelta(days=1)).day)}",
             f"• នៅសល់ {kh_num((year_end-d).days)} ថ្ងៃដល់ចប់ឆ្នាំ"]
    if holiday_name:
        lines += ["", f"🎉 ថ្ងៃបុណ្យ៖ {holiday_name}"]
    lines += ["", "🎊 ពិធីបុណ្យចូលឆ្នាំខ្មែរ", ("ថ្ងៃនេះចំថ្ងៃទី ១៣ មេសា" if d == next_new_year else
              f"នៅសល់ {kh_num((next_new_year-d).days)} ថ្ងៃទៀតដល់ថ្ងៃទី ១៣ មេសា {next_new_year.year}"),
              "", "📌 គន្លឹះ៖ /calendar 15-04-2027 ដើម្បីមើលថ្ងៃផ្សេង"]
    lines.append("⚠️ ចន្ទគតិគណនាតាមវដ្តព្រះចន្ទ ដូច្នេះអាចខុសពីប្រតិទិនខ្មែរផ្លូវការ ១ ថ្ងៃ ឬច្រើនជាងនេះ។")
    await u.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- [12] Khmer food
async def food_cmd(u, c):
    # /food                 -> បញ្ជីម្ហូបខ្មែរ 100 មុខ
    # /food <លេខ|ឈ្មោះ|random>  -> ម្ហូបខ្មែរ
    # /food th               -> បញ្ជីម្ហូបថៃ 100 មុខ
    # /food th <លេខ|ឈ្មោះ|random> -> ម្ហូបថៃ
    args = list(c.args)
    pool, label = FOODS, "ខ្មែរ"
    if args and args[0].lower() in ("th", "ថៃ"):
        pool, label = THAI_FOODS, "ថៃ"
        args = args[1:]
    raw = " ".join(args).strip()
    if not raw:
        lines = [f"🍲 ម្ហូប{label} {len(pool)} មុខ",
                 f"វាយ /food {'th ' if label == 'ថៃ' else ''}<លេខ> ឬ <ឈ្មោះ> ឬ random", ""]
        lines += [f"{i + 1}. {f['name']}" for i, f in enumerate(pool)]
        return await u.message.reply_text("\n".join(lines)[:4000])
    if raw.lower() == "random":
        f = random.choice(pool)
    elif raw.isdigit() and 1 <= int(raw) <= len(pool):
        f = pool[int(raw) - 1]
    else:
        match = [x for x in pool if raw in x["name"]]
        if not match:
            return await u.message.reply_text(f"រកមិនឃើញម្ហូប \"{raw}\" ទេ 🍲 វាយ /food ដើម្បីមើលបញ្ជី")
        f = match[0]
    text = (f"🍲 {f['name']}\n\n🧾 គ្រឿងផ្សំ:\n" + "\n".join(f"• {x}" for x in f["ingr"])
            + "\n\n👩‍🍳 របៀបធ្វើ:\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(f["steps"], 1)))
    if f.get("img"):
        try:
            return await u.message.reply_photo(photo=f["img"], caption=text[:1024])
        except Exception:
            pass
    await u.message.reply_text(text)


# ---------------------------------------------------------------- [14] health
HEALTH_NOTE = "⚠️ ព័ត៌មានទូទៅសម្រាប់ការអប់រំ មិនជំនួសការពិនិត្យ ឬការណែនាំពីគ្រូពេទ្យទេ។"
EXERCISE_TIPS = [
    "🚶 ដើរលឿន ៣០ នាទីក្នុងមួយថ្ងៃ ឬបែងចែកជា ១០ នាទី ៣ ដង។",
    "🏃 គោលដៅសកម្មភាពកម្រិតមធ្យម ១៥០–៣០០ នាទីក្នុងមួយសប្តាហ៍។",
    "🏋️ ហាត់កម្លាំងសាច់ដុំយ៉ាងតិច ២ ថ្ងៃក្នុងមួយសប្តាហ៍ ដូចជា Squat, Push-up និង Plank។",
    "🚴 ជិះកង់ ហែលទឹក ឬដើរលឿន ជាជម្រើសសម្រាប់បេះដូង និងសួត។",
    "🧘 កម្តៅសាច់ដុំ ៥–១០ នាទីមុនហាត់ និងបន្ថយល្បឿនក្រោយហាត់។",
    "💧 ផឹកទឹកជាប្រចាំ និងបន្ថែមទឹកតាមការបាត់បង់ញើស។",
    "📈 បង្កើនរយៈពេល ឬកម្រិតហាត់បន្តិចម្តងៗ កុំបង្ខំរាងកាយភ្លាមៗ។",
    "😴 គេងឱ្យបាន ៧–៩ ម៉ោង និងទុកពេលសម្រាកសាច់ដុំ។",
    "🪑 បើអង្គុយយូរ ចូរក្រោកដើរ ឬលាតសន្ធឹងរៀងរាល់ ៣០–៦០ នាទី។",
    "❤️ បើឈឺទ្រូង វិលមុខខ្លាំង ឬដង្ហើមខ្លីខុសធម្មតា ត្រូវបញ្ឈប់ការហាត់ និងស្វែងរកជំនួយវេជ្ជសាស្ត្រ។",
]
DIET_TIPS = [
    "🥬 បំពេញចានប្រហែលពាក់កណ្តាលដោយបន្លែ និងផ្លែឈើចម្រុះពណ៌។",
    "🐟 បញ្ចូលប្រូតេអ៊ីនពីត្រី ស៊ុត សាច់គ្មានខ្លាញ់ សណ្តែក ឬតៅហ៊ូ។",
    "🍚 ជ្រើសធញ្ញជាតិមិនសូវកែច្នៃ ដូចជាអង្ករសម្រូប និងដំឡូងក្នុងបរិមាណសមរម្យ។",
    "🥜 ជ្រើសខ្លាញ់ល្អពីគ្រាប់ធញ្ញជាតិ គ្រាប់សណ្តែក និងប្រេងរុក្ខជាតិ។",
    "🧂 កាត់បន្ថយអំបិល ទឹកត្រី និងអាហារកែច្នៃដែលមានសូដ្យូមខ្ពស់។",
    "🥤 កាត់បន្ថយភេសជ្ជៈផ្អែម និងផឹកទឹកស្អាតជាចម្បង។",
    "🍟 កំណត់អាហារចៀន ផ្អែម និងអាហាររហ័ស មិនចាំបាច់ហាមទាំងស្រុងទេ។",
    "⏰ បរិភោគទៀងទាត់ ស្តាប់សញ្ញាឃ្លាន និងឆ្អែតរបស់រាងកាយ។",
    "🧼 លាងដៃ និងរក្សាអាហារឱ្យស្អាត ដើម្បីបន្ថយហានិភ័យពុលអាហារ។",
    "🥛 ជ្រើសទឹកដោះគោ ឬប្រភពកាល់ស្យូមសមស្របតាមតម្រូវការរបស់ខ្លួន។",
]
HEALTHY_KH_FOODS = ["ត្រីស្ទឹង ឬត្រីអាំង/ស្ងោរ", "សម្លម្ជូរ និងសម្លបន្លែដែលប្រើប្រេងតិច",
                    "ស្ពៃ ត្រកួន ត្រឡាច ល្ពៅ និងបន្លែតាមរដូវ", "ស៊ុត សណ្តែក និងតៅហ៊ូ",
                    "ចេក ល្ហុង ក្រូច និងផ្លែឈើស្រស់តាមរដូវ", "ដំឡូងជ្វា និងអង្ករសម្រូប"]

async def health_menu(u, c):
    await u.message.reply_text(
        "🩺 មជ្ឈមណ្ឌលព័ត៌មានសុខភាព\n\n"
        "🏃 /exercise — ការហាត់ប្រាណ ការកម្តៅសាច់ដុំ និងការសម្រាក\n"
        "🥗 /diet — អាហារូបត្ថម្ភ ការរៀបចំចានអាហារ និងម្ហូបខ្មែរ\n"
        "🔥 /bmr ភេទ អាយុ កម្ពស់ ទម្ងន់ — គណនា BMR, BMI និងកាឡូរីប្រើប្រាស់ប្រចាំថ្ងៃ\n"
        "ឧទាហរណ៍៖ /bmr ប្រុស ២៥ ១៧០ ៦៥\n\n"
        "📌 BMR គឺថាមពលដែលរាងកាយប្រើពេលសម្រាក។ BMI គ្រាន់តែជាសូចនាករបឋម មិនមែនរោគវិនិច្ឆ័យទេ។\n\n" + HEALTH_NOTE)

async def exercise(u, c):
    lines = ["🏃 មគ្គុទ្ទេសក៍លំហាត់ប្រាណ", "", "🎯 គោលដៅសម្រាប់មនុស្សពេញវ័យ៖"]
    lines += ["• សកម្មភាពមធ្យម ១៥០–៣០០ នាទី/សប្តាហ៍ ឬសកម្មភាពខ្លាំង ៧៥–១៥០ នាទី។",
              "• ហាត់ពង្រឹងសាច់ដុំយ៉ាងតិច ២ ថ្ងៃ/សប្តាហ៍។", "", "💡 គន្លឹះអនុវត្ត៖"]
    lines += [f"{i}. {tip}" for i, tip in enumerate(EXERCISE_TIPS, 1)]
    lines += ["", "🗓 គំរូកាលវិភាគសាមញ្ញ៖", "• ចន្ទ/ពុធ/សុក្រ៖ ដើរលឿន ៣០ នាទី",
              "• អង្គារ/សៅរ៍៖ ហាត់កម្លាំង ២០–៣០ នាទី", "• ព្រហស្បតិ៍/អាទិត្យ៖ លាតសន្ធឹង ឬសម្រាកតាមសមត្ថភាព", "", HEALTH_NOTE]
    await u.message.reply_text("\n".join(lines))

async def diet(u, c):
    lines = ["🥗 មគ្គុទ្ទេសក៍អាហារូបត្ថម្ភ", "", "🍽 របៀបរៀបចំចានអាហារ៖",
             "• ½ ចាន៖ បន្លែ និងផ្លែឈើ", "• ¼ ចាន៖ ប្រូតេអ៊ីន ដូចជា ត្រី ស៊ុត សណ្តែក",
             "• ¼ ចាន៖ បាយ ដំឡូង ឬធញ្ញជាតិ", "• បន្ថែមទឹកស្អាត និងខ្លាញ់ល្អក្នុងកម្រិតសមរម្យ", "", "💡 គន្លឹះប្រចាំថ្ងៃ៖"]
    lines += [f"{i}. {tip}" for i, tip in enumerate(DIET_TIPS, 1)]
    lines += ["", "🍲 ជម្រើសម្ហូបខ្មែរដែលអាចរៀបចំឱ្យមានតុល្យភាព៖"]
    lines += [f"• {x}" for x in HEALTHY_KH_FOODS]
    lines += ["", "📌 តម្រូវការអាហារខុសគ្នាតាមអាយុ សកម្មភាព និងស្ថានភាពសុខភាព។", HEALTH_NOTE]
    await u.message.reply_text("\n".join(lines))

async def bmr(u, c):
    if u.effective_chat.type != "private":
        return await u.message.reply_text("🔒 សូមប្រើ /bmr ក្នុងការជជែកផ្ទាល់ជាមួយខ្ញុំ ដើម្បីការពារព័ត៌មានផ្ទាល់ខ្លួន។")
    if len(c.args) != 4:
        return await u.message.reply_text("ប្រើ៖ /bmr ភេទ អាយុ កម្ពស់(cm) ទម្ងន់(kg)\nឧ. /bmr ប្រុស ២៥ ១៧០ ៦៥")
    sex, age, h, w = c.args[0].lower(), c.args[1], c.args[2], c.args[3]
    if sex in ("ប្រុស", "m", "male"):
        male = True
    elif sex in ("ស្រី", "f", "female"):
        male = False
    else:
        return await u.message.reply_text("ភេទត្រូវជា ប្រុស ឬ ស្រី។")
    try:
        age, h, w = int(age.translate(KH_ASCII_DIGITS)), float(h.translate(KH_ASCII_DIGITS)), float(w.translate(KH_ASCII_DIGITS))
    except (ValueError, AttributeError):
        return await u.message.reply_text("អាយុ កម្ពស់ និងទម្ងន់ត្រូវជាលេខ។")
    if not (18 <= age <= 100 and 100 <= h <= 250 and 30 <= w <= 300):
        return await u.message.reply_text("សម្រាប់ការគណនានេះ សូមបញ្ចូលអាយុ ១៨–១០០ ឆ្នាំ កម្ពស់ ១០០–២៥០ សម. និងទម្ងន់ ៣០–៣០០ គីឡូក្រាម។")
    bmr_value = 10 * w + 6.25 * h - 5 * age + (5 if male else -161)
    bmi = w / ((h / 100) ** 2)
    factors = [("មិនសូវហាត់ប្រាណ", 1.2), ("សកម្មភាពស្រាល ១–៣ ថ្ងៃ/សប្តាហ៍", 1.375),
               ("សកម្មភាពមធ្យម ៣–៥ ថ្ងៃ/សប្តាហ៍", 1.55), ("សកម្មភាពខ្លាំង ៦–៧ ថ្ងៃ/សប្តាហ៍", 1.725)]
    tdee = bmr_value * 1.2
    bmi_label = "ទម្ងន់ទាប" if bmi < 18.5 else ("ជួរទម្ងន់ធម្មតា" if bmi < 25 else ("លើសទម្ងន់" if bmi < 30 else "ធាត់តាមសន្ទស្សន៍ BMI"))
    lines = ["📊 លទ្ធផលគណនាសុខភាព", "━━━━━━━━━━━━━━",
             f"👤 ភេទ៖ {'ប្រុស' if male else 'ស្រី'} | អាយុ៖ {kh_num(age)} ឆ្នាំ",
             f"📏 កម្ពស់៖ {kh_num(h)} សម. | ⚖️ ទម្ងន់៖ {kh_num(w)} គីឡូក្រាម", "",
             f"🔥 BMR៖ {bmr_value:,.0f} kcal/ថ្ងៃ", "ថាមពលប្រើប្រាស់ពេលសម្រាក",
             f"⚖️ BMI៖ {bmi:.1f} — {bmi_label}", "សម្រាប់មនុស្សពេញវ័យប៉ុណ្ណោះ និងមិនមែនជារោគវិនិច្ឆ័យ។", "",
             "🍚 កាឡូរីថែរក្សាទម្ងន់ប្រហាក់ប្រហែលតាមសកម្មភាព៖"]
    lines += [f"• {name}៖ {bmr_value * factor:,.0f} kcal/ថ្ងៃ" for name, factor in factors]
    lines += ["", f"📌 បើមិនសូវហាត់ប្រាណ ការប៉ាន់ស្មាន TDEE គឺប្រហែល {tdee:,.0f} kcal/ថ្ងៃ។",
              "កាឡូរីពិតប្រាកដអាចខុសគ្នាតាមសាច់ដុំ សុខភាព និងសកម្មភាពប្រចាំថ្ងៃ។", "", HEALTH_NOTE]
    await u.message.reply_text("\n".join(lines))


FOREX_GLOSSARY = [
    ("cpi", "CPI (សន្ទស្សន៍តម្លៃអ្នកប្រើប្រាស់): វាស់អតិផរណា។ ខ្ពស់ជាងការព្យាករណ៍ ជាធម្មតាធ្វើឱ្យរូបិយប័ណ្ណនោះកាន់តែរឹង"),
    ("nonfarm", "NFP (ការងារក្រៅវិស័យកសិកម្ម): វាស់ការងារថ្មីរបស់សហរដ្ឋអាមេរិក ផលប៉ះពាល់ខ្ពស់ទៅលើទីផ្សារ"),
    ("interest rate", "ការសម្រេចអត្រាការប្រាក់: ធនាគារកណ្តាលកំណត់ថ្លៃខ្ចីប្រាក់ ដែលប៉ះពាល់ដល់រូបិយប័ណ្ណ និងទីផ្សារ"),
    ("fomc", "FOMC: គណៈកម្មការទីផ្សារបើកចំហនៃធនាគារកណ្តាលអាមេរិក ដែលសម្រេចអត្រាការប្រាក់"),
    ("gdp", "GDP (ផលិតផលក្នុងស្រុកសរុប): វាស់កំណើនសេដ្ឋកិច្ច ខ្ពស់ជាង ឬទាបជាងការព្យាករណ៍ មានផលប៉ះពាល់"),
    ("pmi", "PMI: ការស្ទង់មតិវិស័យផលិតកម្ម ឬសេវា។ លើ 50 មានន័យថាសេដ្ឋកិច្ចកំពុងពង្រីក"),
    ("unemployment", "អត្រាអត់ការងារ: ភាគរយនៃអ្នកដែលស្វែងរកការងារ។ ទាបជាងការព្យាករណ៍ ជាទូទៅវិជ្ជមានចំពោះរូបិយប័ណ្ណ"),
]
FOREX_IMPACT = {"High": "🔴 ខ្ពស់", "Medium": "🟠 មធ្យម", "Low": "🟢 ទាប", "Holiday": "⚪ ថ្ងៃឈប់សម្រាក"}


async def forex_cmd(u, c):
    try:
        events = await get_json("https://nfs.faireconomy.media/ff_calendar_thisweek.json")
    except Exception:
        return await u.message.reply_text("មិនអាចទាញទិន្នន័យ Forex Factory បានទេ 😢")
    now = dt.datetime.now(dt.timezone.utc)
    rows = []
    for e in events:
        if e.get("impact") != "High":
            continue
        try:
            t = dt.datetime.fromisoformat(e["date"])
        except Exception:
            continue
        if now - dt.timedelta(hours=1) <= t <= now + dt.timedelta(days=3):
            rows.append((t, e))
    rows.sort(key=lambda x: x[0])
    lines = ["💹 ព្រឹត្តិការណ៍ Forex ផលប៉ះពាល់ខ្ពស់", "(៣ ថ្ងៃខាងមុខ ម៉ោងភ្នំពេញ)", ""]
    if not rows:
        lines.append("គ្មានព្រឹត្តិការណ៍ផលប៉ះពាល់ខ្ពស់ក្នុង ៣ ថ្ងៃខាងមុខទេ")
    glossary = set()
    for t, e in rows[:10]:
        title = e.get("title", "")
        local = t.astimezone(TZ)
        lines.append(f"• {local:%d-%m %H:%M} | {e.get('country', '')} | {FOREX_IMPACT.get(e.get('impact'), '')}")
        lines.append(f"  {title}")
        lines.append(f"  ការព្យាករណ៍: {e.get('forecast') or '-'} | តួលេខមុន: {e.get('previous') or '-'}")
        for kw, txt in FOREX_GLOSSARY:
            if kw in title.lower():
                glossary.add(txt)
    if glossary:
        lines += ["", "📘 ការពន្យល់:"] + [f"• {g}" for g in sorted(glossary)]
    lines += ["", "ℹ️ ការព្យាករណ៍ និងតួលេខមុនជាការប៉ាន់ស្មាន លទ្ធផលពិតអាចខុសពីនេះ",
              "🔗 https://www.forexfactory.com/calendar"]
    await u.message.reply_text("\n".join(lines), disable_web_page_preview=True)


def queue_delete(chat_id, msg_id, seconds):
    DATA.setdefault("pending_del", []).append([int(chat_id), int(msg_id), time.time() + seconds, 0])
    save()


async def sweep_deletes(ctx: ContextTypes.DEFAULT_TYPE):
    now = time.time()
    q = DATA.get("pending_del", [])
    due = [x for x in q if x[2] <= now]
    if not due:
        return
    keep = [x for x in q if x[2] > now]
    for item in due:
        chat_id, msg_id, _, tries = (list(item) + [0])[:4]
        try:
            await ctx.bot.delete_message(chat_id, msg_id)
            print(f"[លុបសារ] បានលុប {msg_id} ក្នុងក្រុម {chat_id}")
        except Exception as e:
            low = str(e).lower()
            if "not found" in low or "can't be deleted" in low:
                print(f"[លុបសារ] បានលុបរួចហើយ {msg_id} ក្នុងក្រុម {chat_id}: {e!r}")
            elif tries < 10:
                print(f"[លុបសារ] ព្យាយាមម្តងទៀត {msg_id} ក្នុងក្រុម {chat_id} (លើកទី {tries + 1}): {e!r}")
                keep.append([chat_id, msg_id, now + 60, tries + 1])
            else:
                print(f"[លុបសារ] បោះបង់ {msg_id} ក្នុងក្រុម {chat_id}: {e!r}")
    DATA["pending_del"] = keep
    save()


async def inactive_sweep(ctx: ContextTypes.DEFAULT_TYPE):
    """Ban សមាជិកដែលមិនមានសកម្មភាពលើស INACTIVE_DAYS ថ្ងៃ (មិនរួមបញ្ចូល admin)"""
    limit = time.time() - INACTIVE_DAYS * 86400
    changed = False
    for chat_id, users in list(DATA.get("seen", {}).items()):
        for uid, info in list(users.items()):
            if info["t"] > limit:
                continue
            try:
                m = await ctx.bot.get_chat_member(int(chat_id), int(uid))
                if m.status in ("administrator", "creator", "left", "kicked"):
                    users.pop(uid, None)
                    changed = True
                    continue
                await ctx.bot.ban_chat_member(int(chat_id), int(uid))
                print(f"[អសកម្ម] បាន Ban {info.get('name')} ({uid}) ពីក្រុម {chat_id}")
                users.pop(uid, None)
                changed = True
            except Exception as e:
                print(f"[អសកម្ម] បរាជ័យ {uid} ក្នុងក្រុម {chat_id}: {e!r}")
    if changed:
        save()


async def schedule_delete(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """សារសមាជិកក្នុងក្រុម លុបបន្ទាប់ពី 24 ម៉ោង និងកត់ត្រាសកម្មភាពចុងក្រោយ"""
    msg, chat, user = u.effective_message, u.effective_chat, u.effective_user
    if not msg or chat.type not in ("group", "supergroup"):
        return
    queue_delete(chat.id, msg.message_id, MEMBER_DELETE_SECONDS)
    if user and not user.is_bot:
        DATA.setdefault("seen", {}).setdefault(str(chat.id), {})[str(user.id)] = {
            "t": time.time(), "name": user.first_name}
        save()


async def _address(lat, lon, lang):
    d = await get_json("https://nominatim.openstreetmap.org/reverse", lat=lat, lon=lon,
                       format="json", zoom=14, addressdetails=1, **{"accept-language": lang})
    a = d.get("address", {})

    def first(keys):
        return next((a[k] for k in keys if a.get(k)), "")
    commune = first(["village", "hamlet", "suburb", "neighbourhood", "quarter"])
    district = first(["county", "municipality", "city_district", "state_district", "town", "city"])
    province = first(["state", "province", "region"])
    return [x for x in (commune, district, province) if x]


async def reverse_name(lat, lon):
    try:
        km = await _address(lat, lon, "km")
        en = await _address(lat, lon, "en")
    except Exception:
        return "ទីតាំងរបស់អ្នក"
    if not km and not en:
        return "ទីតាំងរបស់អ្នក"
    if not km:
        return ", ".join(en)
    if not en or en == km:
        return ", ".join(km)
    return f"{', '.join(km)} ({', '.join(en)})"


async def chatid(u, c):
    await u.message.reply_text(f"🆔 Chat ID: {u.effective_chat.id}")


async def testdaily_cmd(u, c):
    """admin: ផ្ញើសារ ៧ ព្រឹកភ្លាមៗ ដើម្បីពិនិត្យថាការផ្ញើដំណើរការ"""
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    await c.bot.send_message(u.effective_chat.id, await build_daily(str(u.effective_chat.id)))


async def activity_cmd(u, c):
    """admin: ពិនិត្យសកម្មភាពសមាជិក និងស្ថានភាពការលុប"""
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    cid = str(u.effective_chat.id)
    seen = DATA.get("seen", {}).get(cid, {})
    now = time.time()
    warn_days = INACTIVE_DAYS - 5
    at_risk = sorted([(now - i["t"]) / 86400 for i in seen.values() if (now - i["t"]) / 86400 >= warn_days],
                     reverse=True)
    lines = ["📊 ការពិនិត្យសកម្មភាព",
             f"• សមាជិកដែលបានតាមដាន: {len(seen)}",
             f"• ច្បាប់ Ban: គ្មានសកម្មភាព {INACTIVE_DAYS} ថ្ងៃ",
             f"• ជិតត្រូវ Ban (≥ {warn_days} ថ្ងៃ): {len(at_risk)}",
             f"• សារកំពុងរង់ចាំលុប: {len(DATA.get('pending_del', []))}",
             f"• ក្រុមចុះបញ្ជីសម្រាប់ ៧ ព្រឹក: {'✅' if cid in DATA.get('daily', {}) else '❌'}",
             "", "⚠️ សមាជិកដែលមិនបានផ្ញើសារចាប់តាំងពីកំណែនេះ មិនទាន់ត្រូវបានតាមដាន"]
    await u.message.reply_text("\n".join(lines))


async def checkprivacy_cmd(u, c):
    """admin: ពិនិត្យការការពារសារក្នុងក្រុម"""
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    chat = u.effective_chat
    if chat.type == "private":
        return await u.message.reply_text("ពាក្យបញ្ជានេះប្រើក្នុងក្រុមប៉ុណ្ណោះ")
    info = await c.bot.get_chat(chat.id)
    protected = getattr(info, "has_protected_content", False)
    me = await c.bot.get_chat_member(chat.id, c.bot.id)
    can_del = me.status == "creator" or getattr(me, "can_delete_messages", False)
    lines = [
        "🔐 ការពិនិត្យការការពារក្រុម",
        f"• ការហាមផ្ញើបន្ត/រក្សាទុក (ក្រុម): {'✅ បើក' if protected else '❌ បិទ'}",
        f"• ការហាមផ្ញើបន្ត/រក្សាទុក (សារ bot): {'✅ បើក' if True else '❌ បិទ'}",
        f"• ការបិទតំណពីសមាជិក: ✅ បើក (សារអត្ថបទ)",
        f"• សិទ្ធិលុបសាររបស់ bot: {'✅ មាន' if can_del else '❌ គ្មាន'}",
        "",
        "⚠️ Telegram មិនអាចបិទការថតអេក្រង់ (screenshot) បានទេ",
        "⚠️ សារសមាជិកក្នុងក្រុម bot មិនអាចបិទការ forward/save បានទេ",
        "👉 ដើម្បីបិទសារសមាជិក៖ Group → Permissions → Restrict saving content ",
    ]
    await u.message.reply_text("\n".join(lines))


async def checkdel(u, c):
    chat = u.effective_chat
    if chat.type == "private":
        return await u.message.reply_text("ពាក្យបញ្ជានេះប្រើក្នុងក្រុមប៉ុណ្ណោះ")
    me = await c.bot.get_chat_member(chat.id, c.bot.id)
    can = getattr(me, "can_delete_messages", False)
    pending = len(DATA.get("pending_del", []))
    lines = ["🔍 ការពិនិត្យលុបស្វ័យប្រវត្តិ",
             f"• ស្ថានភាព bot: {me.status}",
             f"• សិទ្ធិលុបសារ: {'✅ មាន' if can or me.status == 'creator' else '❌ គ្មាន (ត្រូវបើកជា Admin)'}",
             f"• សារកំពុងរង់ចាំលុប: {pending}",
             f"• សារ bot លុបបន្ទាប់ពី {BOT_DELETE_SECONDS // 3600} ម៉ោង",
             f"• សារសមាជិកលុបបន្ទាប់ពី {MEMBER_DELETE_SECONDS // 3600} ម៉ោង",
             f"• Ban សមាជិកដែលអស់សកម្មភាព {INACTIVE_DAYS} ថ្ងៃ (ពិនិត្យម៉ោង 06:00)",
             "", "⚠️ បើ Railway Restart សារដែលកំពុងរង់ចាំនឹងមិនត្រូវលុប"]
    await u.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- [15] fuel & horoscope
KH_ANIMALS = ["ជូត", "ឆ្លូវ", "ខាល", "ថោះ", "រោង", "ម្សាញ់", "មមី", "មមែ", "វក", "រកា", "ចចក", "កុរ"]


# ---------------------------------------------------------------- [15] fuel & horoscope


KH_ZODIAC = [((1, 20), "កាពរីកូន"), ((2, 19), "អាកួរីស"), ((3, 20), "ពីសេស"), ((4, 19), "អារីស"),
             ((5, 20), "ទូរ៉ូស"), ((6, 20), "ជេមិនី"), ((7, 22), "ខេនស័រ"), ((8, 22), "លេអូ"),
             ((9, 22), "វឺហ្គោ"), ((10, 22), "លីបរ៉ា"), ((11, 21), "ស្កត់ហ្គីអូ"),
             ((12, 21), "សាជីតែរ"), ((12, 31), "កាពរីកូន")]
KH_ANIMALS = ["ជូត", "ឆ្លូវ", "ខាល", "ថោះ", "រោង", "ម្សាញ់", "មមី", "មមែ", "វក", "រកា", "ច", "កុរ"]
KH_ELEMENTS = {0: "លោហៈ", 1: "លោហៈ", 2: "ទឹក", 3: "ទឹក", 4: "ឈើ", 5: "ឈើ", 6: "ភ្លើង", 7: "ភ្លើង", 8: "ដី", 9: "ដី"}
HORO_MSGS = ["ថ្ងៃនេះសូមផ្តោតលើការសម្រាកឱ្យបានល្អ 🌙",
             "ឱកាសល្អសម្រាប់ការទំនាក់ទំនងថ្មី 🤝",
             "សូមប្រុងប្រយ័ត្នការចំណាយលើរឿងមិនចាំបាច់ 💰",
             "ការខិតខំនឹងទទួលបានលទ្ធផលល្អ 💪",
             "ស្តាប់ចិត្តខ្លួនឯង ហើយសម្រេចចិត្តដោយស្ងប់ 🧘",
             "គ្រួសារ និងមិត្តភក្តិនឹងនាំមកនូវសុភមង្គល ❤️",
             "ថ្ងៃនេះល្អសម្រាប់ការរៀនអ្វីថ្មី 📚"]


def western_sign(m, d):
    for (em, ed), name in KH_ZODIAC:
        if (m, d) <= (em, ed):
            return name
    return "កាពរីកូន"


ZODIAC_DETAIL = {
    "អារីស": ("ចៀម ♈ (21 មីនា – 19 មេសា)", "ក្លាហាន ស្មោះត្រង់ ចាប់ផ្តើមលឿន", "ត្រូវរង់ចាំ និងស្តាប់ឱ្យច្រើនមុនសម្រេច"),
    "ទូរ៉ូស": ("គោ ♉ (20 មេសា – 20 ឧសភា)", "អត់ធ្មត់ ស្មោះត្រង់ រក្សាតម្លៃ", "ត្រូវបើកចិត្តទទួលការផ្លាស់ប្តូរខ្លះ"),
    "ជេមិនី": ("អ្នកភ្លោះ ♊ (21 ឧសភា – 20 មិថុនា)", "ឆ្លាត ចូលចិត្តទំនាក់ទំនង រហ័សប្រាជ្ញា", "ត្រូវបញ្ចប់គម្រោងឱ្យពេញលេញ"),
    "ខេនស័រ": ("ក្ដាម ♋ (21 មិថុនា – 22 កក្កដា)", "ស្រឡាញ់គ្រួសារ ថែទាំអ្នកដទៃ មានអារម្មណ៍ជ្រៅ", "ត្រូវថែទាំខ្លួនឯងផងដែរ"),
    "លេអូ": ("សិង្ហ ♌ (23 កក្កដា – 22 សីហា)", "ដឹកនាំ ទំនុកចិត្តខ្ពស់ ញញឹមជាមួយគេ", "ត្រូវស្តាប់គំនិតអ្នកដទៃផង"),
    "វឺហ្គោ": ("កញ្ញា ♍ (23 សីហា – 22 កញ្ញា)", "ល្អិតល្អន់ ទទួលខុសត្រូវ ចូលចិត្តរបៀប", "ត្រូវកុំរិះរកកំហុសខ្លួនឯងច្រើនពេក"),
    "លីបរ៉ា": ("ជញ្ជីង ♎ (23 កញ្ញា – 22 តុលា)", "យុត្តិធម៌ សិល្បៈ ស្វែងរកតុល្យភាព", "ត្រូវសម្រេចចិត្តឱ្យបានលឿន"),
    "ស្កត់ហ្គីអូ": ("ស្វ៊ែ ♏ (23 តុលា – 21 វិច្ឆិកា)", "ជ្រៅជ្រះ ស្មោះត្រង់ និងមានឆន្ទៈខ្លាំង", "ត្រូវកុំសង្ស័យអ្នកដទៃលើសហេតុ"),
    "សាជីតែរ": ("ធ្នូ ♐ (22 វិច្ឆិកា – 21 ធ្នូ)", "រីករាយ ចូលចិត្តដំណើរ ស្មោះត្រង់", "ត្រូវគិតពីផលវិបាកមុនសម្រេច"),
    "កាពរីកូន": ("ពពែ ♑ (22 ធ្នូ – 19 មករា)", "ទទួលខុសត្រូវ មានវិន័យ ប្រុងប្រយ័ត្ន", "ត្រូវសម្រាកខ្លះ និងកុំធ្វើការហួសកម្លាំង"),
    "អាកួរីស": ("ទឹកដប ♒ (20 មករា – 18 កុម្ភៈ)", "ឯករាជ្យ គិតច្នៃប្រឌិត ស្រឡាញ់សេរីភាព", "ត្រូវបង្ហាញអារម្មណ៍ឱ្យច្រើនជាងមុន"),
    "ពីសេស": ("ត្រី ♓ (19 កុម្ភៈ – 20 មីនា)", "សេចក្តីមេត្តា សិល្បៈ ចិត្តទន់ភ្លន់", "ត្រូវកុំលង់ក្នុងការស្រមៃច្រើនពេក"),
}

ANIMAL_DETAIL = {
    "ជូត": "🐭 ឆ្លាត រហ័ស សម្របខ្លួនបានល្អ ចេះរកឱកាស",
    "ឆ្លូវ": "🐮 ការងារវិរិយភាព ស្មោះត្រង់ អត់ធ្មត់ ទទួលខុសត្រូវ",
    "ខាល": "🐯 ក្លាហាន ដឹកនាំ ចូលចិត្តផ្លាស់ប្តូរ",
    "ថោះ": "🐰 ស្លូតត្រង់ ស្រឡាញ់សន្តិភាព រស់នៅដោយស្ងប់",
    "រោង": "🐲 មានមហិច្ឆតា ទំនុកចិត្ត ចេះទាក់ទាញ",
    "ម្សាញ់": "🐍 ឆ្លាតវៃ ស៊ើបអង្កេត ស្ងប់ស្ងាត់ និងសម្រេចចិត្តល្អ",
    "មមី": "🐴 សកម្ម សេរីភាព រីករាយ ចូលចិត្តការធ្វើដំណើរ",
    "មមែ": "🐑 សុភាព សិល្បៈ សប្បាយ ស្រឡាញ់ភាពកក់ក្តៅ",
    "វក": "🐵 ឆ្លាតវៃ ខ្លាំងផ្នែកគំនិត ចូលចិត្តលេង និងសំណួរ",
    "រកា": "🐔 ល្អិតល្អន់ ទំនួលខុសត្រូវ ចូលចិត្តរបៀបរៀបរយ",
    "ច": "🐶 ស្មោះត្រង់ ការពារគ្រួសារ ទុកចិត្តបាន",
    "កុរ": "🐷 សប្បុរស ស្មោះត្រង់ ចូលចិត្តសុភមង្គល",
}

ELEMENT_DETAIL = {
    "លោហៈ": "លោហៈ (មាស/ប្រាក់) — ច្បាស់លាស់ ម៉ឺងម៉ាត់ និងមានវិន័យ",
    "ទឹក": "ទឹក — បត់បែនបាន ឆ្លាតវៃ ផ្លាស់ប្តូរងាយ",
    "ឈើ": "ឈើ — ពង្រីក សុខដុមរមនា មានចិត្តសប្បុរស",
    "ភ្លើង": "ភ្លើង — ក្តៅគគុក ខ្លាំងក្លា ចូលចិត្តសកម្មភាព",
    "ដី": "ដី — ស្ថិរភាព ស្មោះត្រង់ ថែរក្សាគ្រួសារ",
}


HORO_SIGN_INFO = {
    "កាពរីកូន": ("ដី", "មានវិន័យ ទទួលខុសត្រូវ និងចេះគ្រប់គ្រង", "ភាពតឹងរឹងពេក និងការធ្វើការហួសកម្រិត", "ត្នោត", 8, "ទូរ៉ូស, វឺហ្គោ"),
    "អាកួរីស": ("ខ្យល់", "ឆ្លាត ច្នៃប្រឌិត និងមានគំនិតថ្មី", "ភាពឯកោ និងការពិបាកបញ្ចប់រឿង", "ខៀវ", 4, "ជេមិនី, លីបរ៉ា"),
    "ពីសេស": ("ទឹក", "សប្បុរស ស្រមើស្រមៃ និងមានចិត្តសិល្បៈ", "ការងាយជឿ និងការគិតច្រើនពេក", "ស្វាយ", 7, "ខេនស័រ, ស្កត់ហ្គីអូ"),
    "អារីស": ("ភ្លើង", "ក្លាហាន ខិតខំ និងធ្វើការសម្រេចចិត្តលឿន", "ចិត្តឆាប់ខឹង និងចង់ឈ្នះគ្រប់ពេល", "ក្រហម", 9, "លេអូ, សាជីតែរ"),
    "ទូរ៉ូស": ("ដី", "អត់ធ្មត់ ស្មោះត្រង់ និងចូលចិត្តសុខដុម", "ភាពរឹងចចេស និងការមិនចង់ផ្លាស់ប្តូរ", "បៃតង", 6, "កាពរីកូន, វឺហ្គោ"),
    "ជេមិនី": ("ខ្យល់", "ឆាប់រៀន ចេះនិយាយ និងមានមិត្តច្រើន", "ការមិនស្ថិតស្ថេរ និងការនិយាយលឿនពេក", "លឿង", 5, "អាកួរីស, លីបរ៉ា"),
    "ខេនស័រ": ("ទឹក", "មានចិត្តថែរក្សា ស្មោះ និងយកចិត្តទុកដាក់គ្រួសារ", "ភាពប្រែប្រួលអារម្មណ៍ និងការចងចាំអតីតកាល", "ស", 2, "ពីសេស, ស្កត់ហ្គីអូ"),
    "លេអូ": ("ភ្លើង", "ដឹកនាំ សប្បាយ និងមានទំនុកចិត្តខ្ពស់", "ភាពអំនួត និងចូលចិត្តជាទីកត់សម្គាល់", "មាស", 1, "អារីស, សាជីតែរ"),
    "វឺហ្គោ": ("ដី", "ល្អិតល្អន់ ប្រុងប្រយ័ត្ន និងជួយអ្នកដទៃ", "ការរិះគន់ខ្លួនឯងច្រើនពេក", "ខៀវចាស់", 5, "ទូរ៉ូស, កាពរីកូន"),
    "លីបរ៉ា": ("ខ្យល់", "សមតុល្យ សុភាព និងចូលចិត្តយុត្តិធម៌", "ការសម្រេចចិត្តយឺត និងចង់ពេញចិត្តគ្រប់គ្នា", "ផ្កាឈូក", 6, "ជេមិនី, អាកួរីស"),
    "ស្កត់ហ្គីអូ": ("ទឹក", "ខ្លាំងក្នុងចិត្ត ស្មោះ និងមានការយល់ដឹងជ្រៅ", "ភាពច្រណែន និងការសង្ស័យច្រើន", "ក្រហមចាស់", 9, "ខេនស័រ, ពីសេស"),
    "សាជីតែរ": ("ភ្លើង", "រីករាយ ស្មោះត្រង់ និងចូលចិត្តការផ្សងព្រេង", "ការនិយាយចេញមុខ និងការមិនគិតមុនពេលធ្វើ", "ស្វាយ", 3, "អារីស, លេអូ"),
}

HORO_ANIMAL_INFO = {
    "ជូត": ("ឆ្លាត ខិតខំ និងចេះសន្សំ", "ចិត្តលឿន និងភាពភ័យ", "ឆ្លូវ, រោង"),
    "ឆ្លូវ": ("រឹងមាំ អត់ធ្មត់ និងស្មោះត្រង់", "ចិត្តរឹងពេក", "ជូត, ម្សាញ់"),
    "ខាល": ("ក្លាហាន ចិត្តធំ និងដឹកនាំបាន", "ខឹងលឿន", "មមី, ច"),
    "ថោះ": ("សុភាព ស្ងប់ និងមានមេត្តា", "ខ្លាចការប្រឈម", "មមែ, កុរ"),
    "រោង": ("មានអំណាច ឆាប់ទទួលបានការគោរព", "អួតខ្លួន", "ជូត, វក"),
    "ម្សាញ់": ("ឆ្លាតវៃ ស៊ើបអង្កេតល្អ", "ឆ្លាតពេកនឹងបោកខ្លួនឯង", "ឆ្លូវ, រកា"),
    "មមី": ("សកម្ម ស្មោះ និងចូលចិត្តសេរីភាព", "ឆាប់ខឹង", "ខាល, ច"),
    "មមែ": ("សិល្បៈ ទន់ភ្លន់ និងចិត្តល្អ", "ខ្ជិល និងចូលចិត្តពឹងអ្នកដទៃ", "ថោះ, កុរ"),
    "វក": ("ឆ្លាត កម្សាន្ត និងដោះស្រាយបញ្ហាលឿន", "ឆាប់ផ្លាស់ចិត្ត", "ជូត, រោង"),
    "រកា": ("ត្រង់ ខិតខំ និងមានវិន័យ", "ចង់ផ្ទៀងផ្ទាត់ពេក", "ម្សាញ់, ឆ្លូវ"),
    "ច": ("ស្មោះ យុត្តិធម៌ និងការពារមិត្ត", "ខ្វល់ខ្វាយច្រើន", "ខាល, មមី"),
    "កុរ": ("ដើម មេត្តា និងចូលចិត្តជួយអ្នកដទៃ", "ងាយជឿអ្នកដទៃ", "ថោះ, មមែ"),
}

HORO_LOVE = ["ថ្ងៃនេះគួរនិយាយអ្វីដែលមានន័យជាមួយគូស្នេហ៍ 💕", "មិត្តភាពអាចក្លាយជាក្តីស្រលាញ់ 💗",
             "សូមអត់ធ្មត់ជាមួយអ្នកជិតស្និទ្ធ 🤍", "ថ្ងៃនេះល្អសម្រាប់ការអញ្ជើញនរណាម្នាក់ទទួលទាន 🍽",
             "ការសរសើរខ្លីៗនឹងធ្វើឱ្យទំនាក់ទំនងកាន់តែល្អ 🌹"]
HORO_WORK = ["ការងារដែលរៀបចំល្អនឹងទទួលបានលទ្ធផលល្អ 📈", "ស្តាប់មតិអ្នកដទៃមុនសម្រេចចិត្ត 🧩",
             "ថ្ងៃនេះល្អសម្រាប់ផែនការថ្មី និងការសរសេរ ✍️", "ប្រុងប្រយ័ត្នកំហុសលេខ និងឯកសារ 🗂",
             "ការសហការជាក្រុមនឹងនាំមកនូវជោគជ័យ 🤝"]
HORO_MONEY = ["ចំណាយប្រកបដោយប្រាជ្ញា និងកុំទិញរបស់ដោយកំហឹង 💰", "ឱកាសសន្សំលុយកើតឡើងតាមរយៈការរៀបចំ 🏦",
              "កុំចូលរួមការវិនិយោគដោយមិនស្រាវជ្រាវ 📊", "ថ្ងៃនេះល្អសម្រាប់ការកត់ត្រាចំណាយ 🧾",
              "ប្រាក់ចំណូលអាចមានការកើនឡើងបន្តិច 🪙"]
HORO_HEALTH = ["ដើរលេងបន្តិចនឹងជួយឱ្យចិត្តស្ងប់ 🚶", "ផឹកទឹកឱ្យបានគ្រប់គ្រាន់ 💧",
               "ដេកឱ្យបាន ៧–៨ ម៉ោង 😴", "ញ៉ាំបន្លែ និងផ្លែឈើបន្ថែមថ្ងៃនេះ 🥗",
               "ការសម្រាកខ្លីៗនឹងជួយកាត់បន្ថយភាពតានតឹង 🧘"]


async def horoscope_cmd(u, c):
    usage = ("ប្រើ៖ /horoscope ថ្ងៃ-ខែ-ឆ្នាំកំណើត\n"
             "ឧទាហរណ៍: /horoscope 15-04-1995")
    try:
        b = dt.datetime.strptime(args_text(c).replace("/", "-"), "%d-%m-%Y").date()
    except ValueError:
        return await u.message.reply_text(usage)
    sign = western_sign(b.month, b.day)
    el, strong, weak, color, num, compat = HORO_SIGN_INFO[sign]
    animal = KH_ANIMALS[(b.year - 4) % 12]
    a_strong, a_weak, a_compat = HORO_ANIMAL_INFO[animal]
    a_element = KH_ELEMENTS[b.year % 10]
    doy = dt.datetime.now(TZ).timetuple().tm_yday
    idx = doy + b.day
    lines = [
        f"🔮 ហោរាសាស្ត្រ ថ្ងៃទី {dt.datetime.now(TZ):%d-%m-%Y}",
        "",
        f"♈ រាសី: {sign} (ធាតុ{el})",
        f"🐲 ឆ្នាំកំណើត: {animal} (ធាតុ{a_element})",
        "",
        f"✨ ចំណុចខ្លាំង: {strong}",
        f"⚠️ ត្រូវប្រុងប្រយ័ត្ន: {weak}",
        f"🐾 ឆ្នាំ{animal}: {a_strong}; ប្រុងប្រយ័ត្ន {a_weak}",
        "",
        f"🎨 ពណ៌សំណាង: {color}   🔢 លេខសំណាង: {num}",
        f"💞 សមគ្នាតាមរាសី: {compat}",
        f"🤝 សមគ្នាតាមឆ្នាំ: {a_compat}",
        "",
        "📅 ការព្យាករណ៍ថ្ងៃនេះ:",
        f"💕 ស្នេហ៍: {HORO_LOVE[idx % len(HORO_LOVE)]}",
        f"💼 ការងារ: {HORO_WORK[idx % len(HORO_WORK)]}",
        f"💰 ប្រាក់: {HORO_MONEY[idx % len(HORO_MONEY)]}",
        f"🌿 សុខភាព: {HORO_HEALTH[idx % len(HORO_HEALTH)]}",
        "",
        "⚠️ ជាការកម្សាន្តប៉ុណ្ណោះ មិនមែនជាការសម្រេចចិត្តពិត",
    ]
    await u.message.reply_text("\n".join(lines))


async def guard(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """ការពារ bot: ប្រើបានតែក្នុងក្រុមដែលអនុញ្ញាត និងមិនប្រើក្នុង chat ផ្ទាល់ (លើកលែងម្ចាស់)"""
    chat, user = u.effective_chat, u.effective_user
    if not chat:
        return
    msg = u.effective_message
    text = (msg.text or "") if msg else ""
    if chat.type == "private":
        if OWNER_ID and user and user.id == OWNER_ID:
            return
        if not OWNER_ID and text.startswith("/chatid"):
            return  # ដំបូង ត្រូវដឹង ID របស់អ្នក
        if msg:
            await msg.reply_text("🔒 Bot នេះប្រើបានតែក្នុងក្រុមដែលបានអនុញ្ញាតប៉ុណ្ណោះ")
        raise ApplicationHandlerStop
    allowed = allowed_chat_ids()
    if allowed and chat.id not in allowed:
        print(f"[ការពារ] ចាកចេញពីក្រុមដែលមិនអនុញ្ញាត {chat.id}")
        try:
            await c.bot.leave_chat(chat.id)
        except Exception as e:
            print(f"[ការពារ] មិនអាចចាកចេញ {chat.id}: {e!r}")
        raise ApplicationHandlerStop


HELP = "\n".join([
    "🤖 Koval Bot - បញ្ជី Command",
    "😄 ជជែក: /hello /joke /riddle /quote /roast /compliment /truth /dare /wouldyou /fact",
    "⚽ កីឡា: /sport",
    "🍲 ម្ហូប: /food",
    "🩺 សុខភាព: /health /exercise /diet /bmr",
    "📰 ព័ត៌មាន: /news /tech /weather /exchange /gold /stock /crypto /today /holiday /trend",
    "🔮 ហោរាសាស្ត្រ: /horoscope",
    "💹 Forex: /forex",
    "🎮 ល្បែង: /quiz /guess /dice /coin /rps /wordgame /math /story /poll /rank /reveal",
    "🛠 ឧបករណ៍: /location /calendar /translate /define /calc /convert /remind /timer /time /summary /search /ask",
    "👥 ក្រុម: /rules /welcome /birthday /admin /report /warn /mute /stats /daily /help",
])


async def help_cmd(u, c): await u.message.reply_text(HELP)


# ---------------------------------------------------------------- text handler
LINK_RE = re.compile(
    r"(https?://|www\.|t\.me/|telegram\.me/|facebook\.com|fb\.com|fb\.watch|tiktok\.com|"
    r"youtube\.com|youtu\.be|bit\.ly|\b[\w-]+\.(com|net|org|kh|io|co|me|info|xyz)\b)", re.I)


def has_link(msg):
    if LINK_RE.search(msg.text or ""):
        return True
    return any(e.type in ("url", "text_link") for e in (msg.entities or []))


async def on_text(u: Update, c: ContextTypes.DEFAULT_TYPE):
    m = u.message
    if not m or not m.text:
        return
    if u.effective_chat.type in ("group", "supergroup") and has_link(m):
        if not await is_admin(u, c):
            try:
                await m.delete()
            except Exception:
                pass
            return await c.bot.send_message(u.effective_chat.id,
                f"⛔ {u.effective_user.first_name} មិនអនុញ្ញាតឱ្យផ្ញើតំណក្នុងក្រុមទេ")
    cid, usr = str(u.effective_chat.id), u.effective_user
    if u.effective_chat.type in ("group", "supergroup"):
        if cid not in DATA["daily"] and cid not in DATA.get("daily_off", {}):
            DATA["daily"][cid] = True
            save()
    st = DATA["stats"].setdefault(cid, {}).setdefault(str(usr.id), {"name": usr.first_name, "n": 0})
    st["n"] += 1
    st["name"] = usr.first_name
    h = HISTORY.setdefault(u.effective_chat.id, [])
    h.append(f"{usr.first_name}: {m.text}")
    del h[:-200]
    if st["n"] % 20 == 0:
        save()
    ans = c.chat_data.get("answer")
    if ans:
        if m.text.strip().lower() == ans[0].lower():
            c.chat_data.pop("answer")
            add_score(u.effective_chat.id, usr, 2)
            return await m.reply_text(f"✅ ត្រូវហើយ {usr.first_name}! (+2 ពិន្ទុ)")
        return await m.reply_text(f"❌ ខុសហើយ {usr.first_name}! ព្យាយាមម្តងទៀត ឬវាយ /reveal ដើម្បីមើលចម្លើយ")
    me = c.bot.username
    replied = m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id == c.bot.id
    if u.effective_chat.type == "private" or f"@{me}".lower() in m.text.lower() or replied:
        q = m.text.replace(f"@{me}", "").strip()
        r = await ai(q)
        await m.reply_text(r or random.choice(["😄 ហ៊ាស! ខ្ញុំនៅទីនេះ វាយ /help មើលអ្វីដែលខ្ញុំអាចធ្វើបាន",
                                               "🤖 ហៅខ្ញុំមែនទេ? សាកវាយ /joke ឬ /quiz មើល!"]))


# ---------------------------------------------------------------- auto delete
class AutoDeleteBot(ExtBot):
    """សារ bot ក្នុងក្រុម លុបបន្ទាប់ពី 5 ម៉ោង"""

    async def _post(self, endpoint, data=None, *args, **kwargs):
        result = await super()._post(endpoint, data, *args, **kwargs)
        if endpoint.startswith("send") and endpoint not in NO_DELETE and isinstance(result, dict):
            chat = result.get("chat", {})
            ctype = chat.get("type")
            if result.get("message_id"):
                if ctype in ("group", "supergroup"):
                    queue_delete(chat["id"], result["message_id"], BOT_DELETE_SECONDS)
                elif ctype == "private":
                    queue_delete(chat["id"], result["message_id"], PRIVATE_DELETE_SECONDS)
        return result


# ---------------------------------------------------------------- main
COMMANDS = {
    "hello": hello, "joke": joke, "riddle": riddle, "quote": quote, "roast": roast,
    "compliment": compliment, "truth": truth, "dare": dare, "wouldyou": wouldyou, "fact": fact,
    "news": news, "tech": tech, "sport": sport, "weather": weather, "exchange": exchange,
    "gold": gold, "crypto": crypto, "today": today, "holiday": holiday, "trend": trend,
    "quiz": quiz, "guess": guess, "dice": dice, "coin": coin, "rps": rps,
    "wordgame": wordgame, "math": math_game, "story": story, "poll": poll, "rank": rank,
    "translate": translate, "define": define, "calc": calc, "convert": convert, "remind": remind,
    "timer": timer, "time": time_cmd, "summary": summary, "search": search, "ask": ask,
    "rules": rules, "welcome": welcome, "birthday": birthday, "admin": admin_list, "report": report,
    "warn": warn, "mute": mute, "stats": stats, "daily": daily, "help": help_cmd, "start": help_cmd,
    "reveal": reveal,
    "stock": stock, "calendar": calendar_cmd, "food": food_cmd, "forex": forex_cmd, "location": share_location_cmd, "chatid": chatid, "checkdel": checkdel, "checkprivacy": checkprivacy_cmd, "testdaily": testdaily_cmd, "activity": activity_cmd, "horoscope": horoscope_cmd, "health": health_menu, "exercise": exercise, "diet": diet, "bmr": bmr,
}


# ---------------------------------------------------------------- access control
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)  # លេខ Telegram ID របស់អ្នក (ប្រើក្នុង chat ផ្ទាល់)


def allowed_chat_ids():
    raw = os.getenv("ALLOWED_CHAT_IDS") or os.getenv("DAILY_CHAT_IDS", "")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()}





def main():
    if not BOT_TOKEN:
        raise SystemExit("សូមកំណត់ BOT_TOKEN (export BOT_TOKEN=xxxx)")
    # protect_content=True ត្រូវបានអនុវត្តលើសារ bot ទាំងអស់ (reply, send_message, poll ...)
    # ដោយមិនចាំបាច់ដាក់ក្នុងគ្រប់ reply_text
    defaults = Defaults(tzinfo=TZ, protect_content=True)
    app = (Application.builder()
           .bot(AutoDeleteBot(token=BOT_TOKEN, defaults=defaults))
           .build())
    app.add_handler(MessageHandler(filters.ALL, guard), group=-1)
    for name, fn in COMMANDS.items():
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_member))
    app.add_handler(MessageHandler(filters.LOCATION, on_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, schedule_delete), group=1)
    app.job_queue.run_daily(daily_job, dt.time(7, 0, tzinfo=TZ))
    app.job_queue.run_daily(inactive_sweep, dt.time(6, 0, tzinfo=TZ))
    app.job_queue.run_repeating(sweep_deletes, interval=30, first=15)
    print(f"[ការកំណត់] OWNER_ID={OWNER_ID} ក្រុមអនុញ្ញាត={sorted(allowed_chat_ids())}")
    print("Koval bot កំពុងដំណើរការ...")
    app.run_polling()


if __name__ == "__main__":
    main()

"""
Koval Bot - Telegram Group Bot (50 commands, protected content)
Install:  pip install -r requirements.txt
Run:      BOT_TOKEN=xxxx python koval_bot.py
Optional: GEMINI_API_KEY=xxxx ឬ ANTHROPIC_API_KEY=xxxx  (សម្រាប់ /ask, /summary និងជជែកឆ្លាតវៃ)
"""
import asyncio
import hashlib
import itertools
import time
import unicodedata
from email.utils import parsedate_to_datetime
import traceback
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
from urllib.parse import quote as url_quote, urlparse
from zoneinfo import ZoneInfo

import html
import httpx
from telegram import BotCommand, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (ApplicationHandlerStop, Application, CallbackQueryHandler, CommandHandler, ContextTypes, Defaults,
                          ExtBot, MessageHandler, filters)

BOT_DELETE_SECONDS = 5 * 60 * 60        # សារ bot ក្នុងក្រុម លុបបន្ទាប់ពី 5 ម៉ោង
PRIVATE_DELETE_SECONDS = 15 * 60        # សារ bot ក្នុង chat ផ្ទាល់ លុបបន្ទាប់ពី 15 នាទី
INACTIVE_DAYS = 15  # សមាជិកមិនមានសកម្មភាពលើសនេះ នឹងត្រូវ Ban
MEMBER_DELETE_SECONDS = 24 * 60 * 60  # សារសមាជិកក្នុងក្រុម លុបបន្ទាប់ពី 24 ម៉ោង
NO_DELETE = {"sendPoll"}   # មិនលុប poll ព្រោះលុបហើយ vote ក៏បាត់

from khmer_food import FOODS, THAI_FOODS

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
# ប្រើ Gemini បើមាន GEMINI_API_KEY បើមិនដូច្នេះប្រើ Anthropic
AI_PROVIDER = "gemini" if GEMINI_KEY else "anthropic"
AI_KEY = GEMINI_KEY or ANTHROPIC_KEY
AI_MODEL = os.getenv("AI_MODEL") or ("gemini-flash-latest" if GEMINI_KEY else "claude-sonnet-5-5")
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
except FileNotFoundError:
    DATA = {}
except Exception as e:
    print(f"[ទិន្នន័យ] ឯកសារខូច {e!r}; រក្សាទុកជា .bad")
    os.replace(DATA_FILE, DATA_FILE + ".bad")
    DATA = {}
for k in ("rules", "welcome", "scores", "stats", "warns", "birthdays", "daily"):
    DATA.setdefault(k, {})
HISTORY = {}  # chat_id -> last messages (in memory)


def save():
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=False)
    os.replace(tmp, DATA_FILE)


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


def _ai_fail(msg):
    global LAST_AI_ERROR
    LAST_AI_ERROR = msg
    print("[AI]", msg)
    return None


async def ai(prompt, system=SYSTEM, max_tokens=None):
    global LAST_AI_ERROR
    LAST_AI_ERROR = ""
    if not AI_KEY:
        return _ai_fail("មិនទាន់កំណត់ GEMINI_API_KEY (ឬ ANTHROPIC_API_KEY) ក្នុង Variables")
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            if AI_PROVIDER == "gemini":
                r = await c.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{AI_MODEL}:generateContent",
                    headers={"x-goog-api-key": AI_KEY, "Content-Type": "application/json"},
                    json={"systemInstruction": {"parts": [{"text": system}]},
                          "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                          "generationConfig": {"maxOutputTokens": max_tokens or 2000}})
            else:
                r = await c.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01",
                             "content-type": "application/json"},
                    json={"model": AI_MODEL, "max_tokens": max_tokens or 700, "system": system,
                          "messages": [{"role": "user", "content": prompt}]})
        if r.status_code != 200:
            return _ai_fail(f"{AI_PROVIDER} HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if AI_PROVIDER == "gemini":
            cands = data.get("candidates") or []
            if not cands:
                return _ai_fail(f"gemini គ្មាន candidates: {str(data)[:300]}")
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(x.get("text", "") for x in parts).strip()
            if not text:
                return _ai_fail(f"gemini ចម្លើយទទេ finishReason={cands[0].get('finishReason')}")
        else:
            text = "".join(x.get("text", "") for x in data.get("content", []) if x.get("type") == "text").strip()
            if not text:
                return _ai_fail(f"anthropic ចម្លើយទទេ: {str(data)[:300]}")
        return text
    except Exception as e:
        return _ai_fail(f"error: {e!r}")


async def is_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat, user = update.effective_chat, update.effective_user
    if chat.type == "private":
        return True
    msg = update.effective_message
    if msg and msg.sender_chat and msg.sender_chat.id == chat.id:  # admin អនាមិក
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
        str(user.id), {"name": user.full_name, "pts": 0})
    s["pts"] += pts
    s["name"] = user.full_name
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


def reply_target(u, c):
    """(id, ឈ្មោះពេញ) របស់អ្នកដែលត្រូវ reply។ បើ reply លើសារព្រមានលីងរបស់ bot នឹងយកអ្នកផ្ញើលីង"""
    r = u.message.reply_to_message
    if not r:
        return None
    offender = c.chat_data.get("link_offenders", {}).get(r.message_id)
    if offender:
        return offender
    if not r.from_user or r.from_user.is_bot:
        return None
    return r.from_user.id, r.from_user.full_name


async def add_warning(bot, chat_id, user_id):
    """បន្ថែមការព្រមាន ១ ដង។ ត្រឡប់ (ចំនួន, បានបិទសំឡេងឬអត់)"""
    k = f"{chat_id}:{user_id}"
    n = DATA["warns"].get(k, 0) + 1
    DATA["warns"][k] = 0 if n >= 3 else n
    save()
    if n < 3:
        return n, False
    try:
        await bot.restrict_chat_member(chat_id, user_id, ChatPermissions(can_send_messages=False),
                                       until_date=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))
        return n, True
    except Exception as e:
        print(f"[ព្រមាន] មិនអាចបិទសំឡេង {user_id}: {e!r}")
        return n, False


def target_name(u):
    r = u.message.reply_to_message
    return (r.from_user.full_name if r else u.effective_user.full_name)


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


# ---------------------------------------------------------------- ជជែកកម្សាន្ត៖ មិនជាន់គ្នា
JOKES += [
    "គ្រូ៖ ហេតុអ្វីមកយឺត? សិស្ស៖ ព្រោះផ្លាកសរសេរថា «សាលារៀន បើកយឺតៗ» 🚸",
    "ប្តី៖ អូនចង់ញ៉ាំអី? ប្រពន្ធ៖ អីក៏បាន។ ពីរម៉ោងក្រោយ នៅតែរក «អីក៏បាន» មិនឃើញ 😂",
    "ខ្ញុំមិនខ្ជិលទេ ខ្ញុំគ្រាន់តែសន្សំថាមពល 🔋",
    "លុយខ្ញុំចេះហោះ ចេញថ្ងៃណា បាត់ថ្ងៃហ្នឹង 💸",
    "ខ្ញុំសម្រេចចិត្តតមអាហារ... ចាប់ពីថ្ងៃស្អែក ហើយថ្ងៃស្អែកមិនដែលមកដល់ 🍰",
    "ម៉ោងរោទិ៍ និងខ្ញុំ មិនដែលត្រូវគ្នាទេ ⏰",
    "មិត្ត៖ ឯងនៅណា? ខ្ញុំ៖ ជិតដល់ហើយ (ទើបតែក្រោកពីគេង) 🛌",
    "Wi-Fi ដាច់ ៥ នាទី ទើបដឹងថាក្នុងផ្ទះមានមនុស្សច្រើនណាស់ 📶",
    "ខ្ញុំចូលផ្ទះបាយរកអីញ៉ាំ ៥ ដង ទូទឹកកកនៅដដែល 🧊",
    "គ្រូ៖ ១+១ ស្មើប៉ុន្មាន? សិស្ស៖ គ្រូមិនដឹងដែរឬ? 🤔",
    "ថ្មពិល ១% ហើយខ្ញុំរត់លឿនជាងអ្នករត់ប្រណាំង 🔌",
    "ខ្ញុំនិយាយថា «មើលមួយភាគទៀត» តាំងពី ៦ ភាគមុន 📺",
]
FACTS += [
    "ពន្លឺព្រះអាទិត្យប្រើពេលប្រហែល ៨ នាទី ដើម្បីមកដល់ផែនដី ☀️", "ត្រីបាឡែនខៀវ ជាសត្វធំបំផុតលើផែនដី 🐋",
    "សត្វអូទ្រីស ជាបក្សីធំបំផុត 🐦", "សត្វខ្លាឃ្មុំ Cheetah ជាសត្វរត់លឿនបំផុតលើគោក 🐆",
    "សត្វកវែង និងមនុស្ស មានឆ្អឹងក ៧ ដូចគ្នា 🦒", "មេអំបៅដឹងរសជាតិដោយជើង 🦋",
    "ប្រចៀវជាថនិកសត្វតែមួយក្រុម ដែលហោះបានពិតប្រាកដ 🦇", "ភពព្រហស្បតិ៍ ជាភពធំបំផុតក្នុងប្រព័ន្ធព្រះអាទិត្យ 🪐",
    "មហាសមុទ្រប៉ាស៊ីហ្វិក ធំជាងគេលើពិភពលោក 🌊", "មនុស្សពេញវ័យមានឆ្អឹង ២០៦ 🦴",
    "បេះដូងមនុស្សមាន ៤ ថត ❤️", "ទន្លេសាបហូរបញ្ច្រាសទិសតាមរដូវ 🇰🇭",
    "សេះសមុទ្រឈ្មោលជាអ្នកពរកូន 🐠", "មួយថ្ងៃលើភព Venus វែងជាងមួយឆ្នាំរបស់វា 🌍",
    "ភពសៅរ៍មានដង់ស៊ីតេតិចជាងទឹក 🪐", "សំឡេងធ្វើដំណើរក្នុងទឹក លឿនជាងក្នុងខ្យល់ 🔊",
    "ដំរីលោតមិនបានទេ 🐘", "ផ្សោតគេងដោយខួរក្បាលម្ខាងម្តង 🐬",
    "ខ្លាឃ្មុំតំបន់ប៉ូលមានស្បែកពណ៌ខ្មៅ 🐻‍❄️", "សត្វស្លាប Hummingbird អាចហោះថយក្រោយបាន 🐦",
    "តាមរុក្ខសាស្ត្រ ចេកត្រូវបានរាប់ជាផ្លែប៊ឺរី 🍌",
]
RIDDLES += [
    ("មានមុខ មានទ្រនិច តែគ្មានមាត់ ប្រាប់ពេលបាន?", "នាឡិកា"), ("អ្វីដែលកាន់តែជូត កាន់តែសើម?", "កន្សែង"),
    ("មានធ្មេញច្រើន តែមិនចេះខាំ?", "ក្រាស"), ("ដើរតាមអ្នកពេលមានពន្លឺ?", "ស្រមោល"),
    ("ផ្លែអ្វីមានភ្នែកច្រើន តែមើលមិនឃើញ?", "ម្នាស់"), ("ជារបស់អ្នក តែអ្នកដទៃប្រើច្រើនជាង?", "ឈ្មោះ"),
    ("មានគ្រាប់ចុចស-ខ្មៅច្រើន តែបើកទ្វារមិនបាន?", "ព្យាណូ"), ("អ្វីដែលឡើងរហូត មិនដែលចុះ?", "អាយុ"),
    ("មានទំព័រច្រើន ផ្តល់ចំណេះដឹង?", "សៀវភៅ"), ("ផ្លែអ្វីមានបន្លា ក្លិនខ្លាំង?", "ធុរេន"),
    ("សត្វអ្វីពុនផ្ទះលើខ្នង?", "ខ្យង"), ("កាន់តែឆេះ កាន់តែខ្លី?", "ទៀន"),
    ("ត្រូវបំបែកសិន ទើបប្រើបាន?", "ស៊ុត"), ("ភ្លឺលើមេឃពេលយប់ រាប់មិនអស់?", "ផ្កាយ"),
    ("បើកពេលភ្លៀង បិទពេលរាំង?", "ឆ័ត្រ"), ("មើលទៅវា ឃើញតែខ្លួនឯង?", "កញ្ចក់"),
]
TRUTH_Q += [
    "ឈ្មោះហៅក្រៅរបស់អ្នកកាលពីតូចគឺអ្វី?", "រឿងអ្វីធ្វើឱ្យអ្នកសើចខ្លាំងបំផុត?", "App ណាដែលអ្នកប្រើច្រើនជាងគេ?",
    "ម្ហូបអ្វីដែលអ្នកចម្អិនបានឆ្ងាញ់បំផុត?", "អ្នកណាមានឥទ្ធិពលលើអ្នកបំផុត?", "ចុងក្រោយអ្នកយំដោយសាររឿងអ្វី?",
    "បើឈ្នះឆ្នោត អ្នកទិញអ្វីមុន?", "ទម្លាប់អាក្រក់ណាដែលអ្នកចង់ឈប់?", "រឿងអ្វីដែលអ្នកមោទនភាពបំផុត?",
    "អ្នកចូលចិត្តពេលព្រឹក ឬពេលយប់ ហេតុអ្វី?", "កាដូល្អបំផុតដែលអ្នកធ្លាប់ទទួលគឺអ្វី?", "អ្នកចង់មានមុខរបរអ្វីកាលនៅតូច?",
]
DARE_ACT += [
    "សរសេរប្រយោគមួយដោយប្រើតែ Emoji ឱ្យគេទាយ", "ផ្ញើរូបមេឃពីកន្លែងដែលអ្នកនៅ", "ណែនាំបទចម្រៀងមួយដល់ក្រុម",
    "និយាយអរគុណមិត្តម្នាក់ក្នុងក្រុម", "គូររូបឆ្មាក្នុង ៣០ វិនាទី ហើយផ្ញើមក", "ប្រាប់រឿងកំប្លែងមួយដោយសារសំឡេង",
    "វាយឈ្មោះខ្លួនឯងបញ្ច្រាសអក្សរ", "ប្រាប់ម្ហូបបីមុខដែលចូលចិត្តបំផុត", "ផ្ញើរូបរបស់ពណ៌ក្រហមនៅក្បែរអ្នក",
]
WOULD_OPT += [
    "រស់នៅមាត់សមុទ្រ 🏖", "រស់នៅលើភ្នំ ⛰", "មើលកុនឥតគិតថ្លៃមួយជីវិត 🎬", "ធ្វើដំណើរឥតគិតថ្លៃមួយជីវិត ✈️",
    "មិនប្រើទូរស័ព្ទមួយខែ 📵", "មិនញ៉ាំបង្អែមមួយឆ្នាំ 🍰", "ចេះភាសាគ្រប់ប្រទេស 🗣", "ចេះចម្អិនម្ហូបគ្រប់មុខ 👨‍🍳",
]
QUOTE_START += [
    "ការរៀនពីកំហុសធ្វើឱ្យយើងខ្លាំង", "មិត្តល្អមានតម្លៃជាងមាស", "ការអត់ធ្មត់ផ្តល់ផ្លែផ្កា",
    "ស្នាមញញឹមមួយអាចផ្លាស់ប្តូរថ្ងៃ", "សុខភាពល្អគឺជាទ្រព្យពិត", "ក្តីស្រមៃធំត្រូវការសកម្មភាពតូចៗ",
]
# ---- មាតិកាបន្ថែម (ចំណេះដឹង / ប្រស្នា / កំប្លែង មួយប្រភេទ ៥០)
FACTS += [
    'ទឹកពុះនៅ ១០០°C នៅកម្រិតនីវ៉ូទឹកសមុទ្រ 💧',
    'ទឹកកកអណ្តែតលើទឹក ព្រោះដង់ស៊ីតេតិចជាង 🧊',
    'ពន្លឺធ្វើដំណើរប្រហែល ៣០០,០០០ គីឡូម៉ែត្រក្នុងមួយវិនាទី 💡',
    'ព្រះអាទិត្យជាផ្កាយមួយ ⭐',
    'ព្រះចន្ទមិនបញ្ចេញពន្លឺខ្លួនឯងទេ វាចាំងពន្លឺព្រះអាទិត្យ 🌕',
    'ភពពុធជាភពតូចបំផុតក្នុងប្រព័ន្ធព្រះអាទិត្យ 🪐',
    'ភព Venus ជាភពក្តៅបំផុតក្នុងប្រព័ន្ធព្រះអាទិត្យ 🔥',
    'ភពអង្គារមានពណ៌ក្រហម ដោយសារអុកស៊ីដដែក 🔴',
    'ផែនដីមានផ្ទៃទឹកប្រហែល ៧១% 🌍',
    'ភ្នំអេវឺរ៉េសខ្ពស់ជាងគេ ធៀបនឹងនីវ៉ូទឹកសមុទ្រ 🏔',
    'រណ្តៅសមុទ្រ Mariana ជាកន្លែងសមុទ្រជ្រៅបំផុត 🌊',
    'ទ្វីបអាស៊ីធំជាងគេលើពិភពលោក 🌏',
    'ប្រទេសរុស្ស៊ីមានផ្ទៃដីធំជាងគេ 🗺',
    'បុរីវ៉ាទីកង់ជារដ្ឋតូចបំផុតលើពិភពលោក 🏛',
    'ទ្វីបអង់តាក់ទិកជាទ្វីបត្រជាក់បំផុត ❄️',
    'ហ្គ្រីនឡែនជាកោះធំបំផុតលើពិភពលោក 🏝',
    'ប្រាសាទអង្គរវត្តកសាងក្នុងសតវត្សរ៍ទី ១២ 🛕',
    'ព្រះបាទសូរ្យវរ្ម័នទី ២ ជាអ្នកកសាងប្រាសាទអង្គរវត្ត 👑',
    'ប្រាសាទបាយ័នល្បីដោយសាររូបមុខញញឹមធំៗ 🙂',
    'ប្រាសាទព្រះវិហារត្រូវបានចុះបញ្ជីបេតិកភណ្ឌពិភពលោកឆ្នាំ ២០០៨ 🏯',
    'ប្រាសាទសំបូរព្រៃគុកស្ថិតនៅខេត្តកំពង់ធំ 🧱',
    'របាំព្រះរាជទ្រព្យខ្មែរ ជាបេតិកភណ្ឌវប្បធម៌អរូបីរបស់ពិភពលោក 💃',
    'ល្ខោនស្រមោលស្បែកធំ ជាសិល្បៈបុរាណរបស់ខ្មែរ 🎭',
    'ផ្កាជាតិរបស់កម្ពុជាគឺផ្ការំដួល 🌼',
    'ផ្សោតទន្លេមេគង្គអាចឃើញនៅខេត្តក្រចេះ 🐬',
    'ក្រពើភ្នែកឡាន គឺសត្វល្មូនធំជាងគេដែលនៅរស់ 🐊',
    'ពីងពាងមានជើង ៨ 🕷',
    'សត្វល្អិតមានជើង ៦ 🐜',
    'ត្រីបាឡែនជាថនិកសត្វ មិនមែនត្រីទេ 🐳',
    'ត្រីភាគច្រើនដកដង្ហើមដោយស្រកី 🐟',
    'កង្កែបអាចស្រូបអុកស៊ីសែនតាមស្បែក 🐸',
    'ឃ្មុំរាំដើម្បីប្រាប់គ្នាពីទីតាំងផ្កា 🐝',
    'ស្រមោចអាចលើករបស់ធ្ងន់ជាងខ្លួនច្រើនដង 🐜',
    'អណ្តើកមួយចំនួនអាចរស់លើស ១០០ ឆ្នាំ 🐢',
    'សត្វភេនឃ្វីនជាបក្សីដែលហោះមិនបាន 🐧',
    'ពស់ហិតក្លិនដោយប្រើអណ្តាត 🐍',
    'ឆ្មាមិនអាចដឹងរសផ្អែមបានទេ 🐱',
    'ច្រមុះឆ្កែហិតក្លិនបានពូកែជាងមនុស្សឆ្ងាយណាស់ 🐶',
    'គោមានក្រពះបែងចែកជា ៤ ថត 🐄',
    'ស្នាមម្រាមដៃមនុស្សម្នាក់ៗមិនដូចគ្នាទេ ☝️',
    'ស្បែកជាសរីរាង្គធំបំផុតរបស់រាងកាយ 🧍',
    'ឆ្អឹងភ្លៅជាឆ្អឹងវែងបំផុតក្នុងខ្លួនមនុស្ស 🦵',
    'ឆ្អឹងតូចបំផុតរបស់មនុស្សស្ថិតក្នុងត្រចៀក 👂',
    'ខួរក្បាលប្រើថាមពលប្រហែល ២០% របស់រាងកាយ 🧠',
    'ក្មេងទើបកើតមានឆ្អឹងច្រើនជាងមនុស្សពេញវ័យ 👶',
    'ថ្នាំកូនធ្មេញ (Enamel) ជាសារធាតុរឹងបំផុតក្នុងរាងកាយ 🦷',
    'រុក្ខជាតិស្រូបកាបូនឌីអុកស៊ីត ហើយបញ្ចេញអុកស៊ីសែនពេលធ្វើរស្មីសំយោគ 🌿',
    'ឫស្សីជារុក្ខជាតិដែលដុះលឿនបំផុតមួយ 🎋',
    'ពេជ្រ និងខ្មៅដៃ (Graphite) សុទ្ធតែកើតពីកាបូន 💎',
    'ឥន្ទធនូកើតពីពន្លឺព្រះអាទិត្យឆ្លងកាត់ដំណក់ទឹក 🌈',
]
RIDDLES += [
    ('មានជើងបួន តែដើរមិនបាន?', 'តុ'),
    ('ពាក់លើច្រមុះ ជួយឱ្យមើលច្បាស់?', 'វ៉ែនតា'),
    ('ពាក់លើក្បាល ការពារកម្តៅថ្ងៃ?', 'មួក'),
    ('ពាក់ជាគូ ដើរទៅណាក៏ទៅជាមួយ?', 'ស្បែកជើង'),
    ('កាន់វាសរសេរ កាន់តែប្រើកាន់តែខ្លី?', 'ខ្មៅដៃ'),
    ('លុបកំហុសគេ តែខ្លួនឯងសឹករលីង?', 'ជ័រលុប'),
    ('មានមាត់ស្រួចពីរ ចូលចិត្តកាត់?', 'កន្ត្រៃ'),
    ('ក្បាលត្រូវគេដំ ទើបចូលក្នុងឈើ?', 'ដែកគោល'),
    ('បក់ខ្យល់ឱ្យគេ តែខ្លួនឯងវិលរហូត?', 'កង្ហារ'),
    ('ដាក់អ្វីក៏ត្រជាក់ នៅក្នុងផ្ទះបាយ?', 'ទូទឹកកក'),
    ('និយាយបាន ស្តាប់បាន ដាក់ក្នុងហោប៉ៅបាន?', 'ទូរស័ព្ទ'),
    ('មានកង់ពីរ ត្រូវធាក់ទើបទៅមុខ?', 'កង់'),
    ('ហោះលើមេឃ ដឹកមនុស្សទៅឆ្ងាយ?', 'យន្តហោះ'),
    ('រត់លើទឹក ដឹកមនុស្សឆ្លងទន្លេ?', 'ទូក'),
    ('ហោះពេលមានខ្យល់ ក្មេងកាន់ខ្សែ?', 'ខ្លែង'),
    ('អង្គុយលើវាបាន មានបង្អែកខ្នង?', 'កៅអី'),
    ('ដេកលើវាពេលយប់?', 'គ្រែ'),
    ('កើយក្បាលពេលគេង?', 'ខ្នើយ'),
    ('បាំងមូសពេលគេង?', 'មុង'),
    ('ចាក់សោបាន បើកបាន ចូលចេញរាល់ថ្ងៃ?', 'ទ្វារ'),
    ('ចាក់ចូលរន្ធ ហើយមួលទើបបើកបាន?', 'កូនសោ'),
    ('លាងហើយមានពពុះ?', 'សាប៊ូ'),
    ('ដុសរាល់ព្រឹក ឱ្យធ្មេញស?', 'ច្រាស'),
    ('ឡើងភ្លាមភ្លឺ ចុចម្តងងងឹត?', 'អំពូល'),
    ('ក្តៅខ្លាំង ចម្អិនបាយបាន តែកាន់មិនបាន?', 'ភ្លើង'),
    ('ធ្លាក់ពីលើមេឃ ធ្វើឱ្យដីសើម?', 'ភ្លៀង'),
    ('បក់មកត្រជាក់ តែមើលមិនឃើញ?', 'ខ្យល់'),
    ('រះពេលព្រឹក លិចពេលល្ងាច?', 'ព្រះអាទិត្យ'),
    ('ពេលខ្លះពេញវង់ ពេលខ្លះដូចកណ្តៀវ?', 'ព្រះចន្ទ'),
    ('ចេញក្រោយភ្លៀង មានប្រាំពីរពណ៌?', 'ឥន្ទធនូ'),
    ('ច្រមុះវែង ត្រចៀកធំ?', 'ដំរី'),
    ('កវែងជាងគេ ស៊ីស្លឹកឈើលើចុង?', 'កវែង'),
    ('ឆ្នូតសខ្មៅ រាងដូចសេះ?', 'សេះបង្កង់'),
    ('ព្រឹកឡើងរងាវដាស់គេ?', 'មាន់'),
    ('ចូលចិត្តចាប់កណ្តុរ ស្រែកម៉េវៗ?', 'ឆ្មា'),
    ('ចាំផ្ទះឱ្យម្ចាស់ ចេះព្រុស?', 'ឆ្កែ'),
    ('ធ្វើសំបុក ផ្តល់ទឹកផ្អែម?', 'ឃ្មុំ'),
    ('ស្លាបស្អាត ហើរលើផ្កា ធ្លាប់ជាដង្កូវ?', 'មេអំបៅ'),
    ('ស្រែកពេលយប់ក្រោយភ្លៀង លោតពូកែ?', 'កង្កែប'),
    ('ដើរយឺត មានស្នូករឹង?', 'អណ្តើក'),
    ('ដើរទៅចំហៀង មានតង្កៀបពីរ?', 'ក្តាម'),
    ('វារគ្មានជើង ស្ងួតស្បែកជាប់ៗ?', 'ពស់'),
    ('បញ្ចេញពន្លឺតូចៗពេលយប់?', 'អំពិលអំពែក'),
    ('ផ្លែលឿងកោង សត្វស្វាចូលចិត្ត?', 'ចេក'),
    ('ខាងក្រៅបៃតង ខាងក្នុងក្រហម គ្រាប់ខ្មៅ?', 'ឪឡឹក'),
    ('ខាងក្រៅរឹង ខាងក្នុងមានទឹក?', 'ដូង'),
    ('កាត់វាពេលណា ស្រក់ទឹកភ្នែកពេលនោះ?', 'ខ្ទឹមបារាំង'),
    ('ពណ៌ស ប្រៃ ដាក់ក្នុងម្ហូប?', 'អំបិល'),
    ('ពណ៌ស ផ្អែម ស្រមោចចូលចិត្ត?', 'ស្ករ'),
    ('ដាំក្នុងស្រែ ក្លាយជាបាយរាល់ថ្ងៃ?', 'ស្រូវ'),
]
JOKES += [
    'គ្រូ៖ ធ្វើកិច្ចការផ្ទះហើយនៅ? សិស្ស៖ ផ្ទះខ្ញុំគ្មានកិច្ចការទេគ្រូ មានតែម៉ាក់ 😅',
    'ខ្ញុំមិនភ្លេចទេ ខ្ញុំគ្រាន់តែនឹកមិនឃើញ 🤔',
    'កាបូបខ្ញុំដូចខ្ទឹមបារាំង បើកមើលម្តង ចង់យំម្តង 🧅',
    'អ្នកលក់៖ អាវនេះពាក់ទៅស្អាតណាស់! ខ្ញុំ៖ បងមិនទាន់ឃើញខ្ញុំពាក់ផង 👕',
    'ខ្ញុំរត់រាល់ថ្ងៃ... រត់គេចពីការងារផ្ទះ 🏃',
    'ជញ្ជីងផ្ទះខ្ញុំខូចហើយ វាបង្ហាញលេខធំពេក ⚖️',
    'ម៉ាក់៖ បាយឆ្អិនហើយ! ខ្ញុំ៖ មកហើយ! (មួយម៉ោងក្រោយ) 🍚',
    'ខ្ញុំចូលគេងលឿនណាស់ លឿនម៉ោង ២ ព្រឹក 🌙',
    'ដំបូងថាមើលទូរស័ព្ទ ៥ នាទី ងើបមុខឡើង ភ្លឺបាត់ 📱',
    'ខ្ញុំសន្សំលុយបានច្រើនណាស់ ក្នុងសុបិន 💤',
    'គ្រូ៖ ហេតុអ្វីដេកក្នុងថ្នាក់? សិស្ស៖ ខ្ញុំកំពុងតាមរកក្តីស្រមៃ 😴',
    'មិត្ត៖ ខ្ចីលុយ ១០ ដុល្លារ។ ខ្ញុំ៖ ឯងអានចិត្តខ្ញុំខុសហើយ ខ្ញុំទើបចង់ខ្ចីឯង 🤝',
    'ខ្ញុំញ៉ាំសាឡាត់ហើយ... ជាមួយបាយពីរចាន និងសាច់អាំង 🥗',
    'ភ្លើងដាច់ភ្លាម ទើបគ្រួសារបានជួបមុខគ្នា 🕯',
    'ទូរស័ព្ទធ្លាក់ លឿនជាងបេះដូងខ្ញុំទៅចាប់ 💔',
    'ខ្ញុំមិនខឹងទេ (សរសេរអក្សរធំទាំងអស់) 😤',
    'ការងារច្រើនណាស់ ដូច្នេះខ្ញុំសម្រាកសិន ដើម្បីគិតថាធ្វើអាណាមុន ☕',
    'ពេទ្យ៖ ត្រូវហាត់ប្រាណខ្លះ។ ខ្ញុំ៖ លើកស្លាបព្រារាប់ដែរទេ? 🥄',
    'ប្រពន្ធ៖ មើលខ្ញុំស្លៀកអាវនេះធាត់ទេ? ប្តី៖ ថ្ម Wi-Fi ដាច់ហើយ ស្តាប់មិនឮ 🏃\u200d♂️',
    'ខ្ញុំមានទេពកោសល្យពិសេស គឺរកតេឡេមិនឃើញ ទាំងដែលអង្គុយលើវា 📺',
    'ថ្ងៃច័ន្ទមកលឿន ថ្ងៃសៅរ៍មកយឺត តើអ្នកណារៀបប្រតិទិន? 🗓',
    'ខ្ញុំនិយាយជាមួយខ្លួនឯង ព្រោះត្រូវការយោបល់អ្នកជំនាញ 🧐',
    'មិត្ត៖ ម៉េចស្ងាត់ម្ល៉េះ? ខ្ញុំ៖ កំពុងញ៉ាំ កុំរំខាន 🍜',
    'អាកាសធាតុក្តៅខ្លាំង រហូតកង្ហារសុំច្បាប់សម្រាក 🥵',
    'ខ្ញុំបើកសៀវភៅរៀន សៀវភៅបើកខ្ញុំឱ្យងងុយ 📚',
    'លេខសម្ងាត់ខ្ញុំគឺ «ភ្លេចហើយ» ព្រោះពេលវាយខុស វាប្រាប់ថាភ្លេចហើយ 🔐',
    'អ្នកបើកតាក់ស៊ី៖ ទៅណាបង? ខ្ញុំ៖ ទៅរកក្តីសុខ។ គាត់ដឹកទៅហាងបាយ 🛺',
    'ខ្ញុំចង់ក្រោកពីព្រលឹម តែព្រលឹមក្រោកមុនពេក 🌅',
    'ទិញសៀវភៅ ១០ ក្បាល អានបាន ១ ទំព័រ តែមើលទៅឆ្លាតណាស់ 🤓',
    'ម៉ាក់រកអីក៏ឃើញ ខ្ញុំរកអីក៏ «ម៉ាក់ នៅឯណា?» 👩',
    'ខ្ញុំផ្ញើសារខុសក្រុម ហើយចង់ប្តូរភពរស់នៅ 🚀',
    'ថតរូប ១០០ សន្លឹក រើសបាន ១ ហើយ ១ ហ្នឹងក៏បិទភ្នែក 📸',
    'ខ្ញុំមិនចាស់ទេ គ្រាន់តែខ្នងឈឺមុនអាយុ 🧓',
    'ការតមអាហាររបស់ខ្ញុំល្អណាស់ រហូតដល់ឃើញតូបលក់ចេកចៀន 🍌',
    'គ្រូ៖ ឱ្យឧទាហរណ៍ពីភាពខ្ជិល។ សិស្សប្រគល់ក្រដាសទទេ ហើយបាន ១០ ពិន្ទុ 📄',
    'ខ្ញុំប្រាប់ថា «៥ នាទីទៀតដល់» តាំងពីមិនទាន់ងូតទឹក 🚿',
    'ប្រាក់ខែមកដល់ យើងទើបតែសួស្តីគ្នា វាលាហើយ 👋',
    'ឆ្មាខ្ញុំមើលខ្ញុំ ដូចខ្ញុំជំពាក់ថ្លៃផ្ទះវា 🐱',
    'ឆ្កែខ្ញុំឆ្លាតណាស់ ហៅវាមក វាធ្វើដូចមិនឮ ដូចខ្ញុំអីចឹង 🐶',
    'ខ្ញុំចូលផ្សារទិញតែអំបិល ចេញមកមានបីថង់ធំ អត់មានអំបិល 🛍',
    'ភ្ញៀវមកផ្ទះ ទើបដឹងថាខ្លួនឯងចេះបោសផ្ទះ 🧹',
    'កាមេរ៉ាមុខបើកដោយចៃដន្យ ជារឿងរន្ធត់បំផុតប្រចាំថ្ងៃ 🤳',
    'ខ្ញុំកត់ការងារត្រូវធ្វើ ហើយបាត់ក្រដាសកត់ ✅',
    'ប្អូន៖ បង ចេះហែលទឹកទេ? បង៖ ចេះ... លើគ្រែ 🏊',
    'អ្នកលក់៖ ថែមទៀតទេ? ខ្ញុំ៖ ថែមលុយឱ្យខ្ញុំបានទេ? 💵',
    'ខ្ញុំរង់ចាំភ្លៀងរាំង ដើម្បីទៅធ្វើការ ភ្លៀងយល់ចិត្ត ធ្លាក់ពេញថ្ងៃ ☔',
    'ដាក់ម៉ោងរោទិ៍ ៥ លើក ដើម្បីបានរំខានអ្នកផ្ទះ ៥ ដង ⏰',
    'គូស្នេហ៍៖ អូននឹកបង។ បង៖ នឹកប៉ុនណា? អូន៖ ប៉ុនថ្លៃកាហ្វេមួយកែវ ☕',
    'ខ្ញុំជាអ្នកស្តាប់ល្អ ជាពិសេសពេលគេនិយាយថា «ញ៉ាំបាយ» 👂',
    'រឿងកំប្លែងនេះវែងណាស់... តែខ្ញុំភ្លេចហើយ 🙃',
]
ROASTS = [f"{{n}} {t} {tail}" for t in ROAST_TRAIT for tail in ROAST_TAIL]
COMPLIMENTS = [f"{{n}} {t} {tail}" for t in COMP_TRAIT for tail in COMP_TAIL]
HELLOS = [f"{g} {{n}}! {b}" for g in ("👋 សួស្តី", "😄 ជម្រាបសួរ", "🌟 ហេឡូ", "🎉 ស្វាគមន៍", "🙌 យ៉ូ",
                                      "🤗 រីករាយដែលបានជួប", "✨ សួស្តីមិត្ត", "🌸 ជម្រាបសួរ លោក/អ្នក")
          for b in ("ថ្ងៃនេះយ៉ាងម៉េចដែរ?", "ញ៉ាំបាយហើយនៅ? 🍚", "សូមឱ្យមានថ្ងៃល្អ 🍀", "មកលេងហ្គេមអត់? 🎮",
                    "ចង់ស្តាប់រឿងកំប្លែងទេ? 😂", "នឹកដែរតើ 🤭", "សុខសប្បាយជាទេ? 🙏", "វាយ /fun មកលេងគ្នា!",
                    "ថ្ងៃនេះមានរឿងអីសប្បាយ? 💬", "កុំភ្លេចផឹកទឹក 💧")]

FUN = {  # kind: (ស្លាក, ក្បាលសារ, បញ្ជី, ការណែនាំសម្រាប់ AI បង្កើតថ្មី)
    "joke": ("😂 រឿងកំប្លែង", "", JOKES, "រឿងកំប្លែងខ្លីៗ សមរម្យ"),
    "riddle": ("🧩 ប្រស្នា", "🧩 ", RIDDLES, "ប្រស្នា ដែលចម្លើយជាពាក្យខ្មែរតែមួយ ជាទម្រង់ [សំណួរ, ចម្លើយ]"),
    "fact": ("💡 ចំណេះដឹង", "💡 ", FACTS, "ការពិតគួរឱ្យចាប់អារម្មណ៍ ដែលប្រាកដថាត្រឹមត្រូវ"),
    "quote": ("💬 ពាក្យពេចន៍", "💬 ", [f"{a} {b}" for a in QUOTE_START for b in QUOTE_END], "ពាក្យលើកទឹកចិត្ត"),
    "truth": ("🫣 Truth", "🫣 Truth: ", TRUTH_Q, "សំណួរ Truth សមរម្យសម្រាប់មិត្តភក្តិ"),
    "dare": ("😈 Dare", "😈 Dare: ", [f"{a} {t} 🎯" for a in DARE_ACT for t in DARE_TARGET],
             "ការប្រកួត Dare ដែលមានសុវត្ថិភាព និងមិនធ្វើឱ្យអាម៉ាស់"),
    "wouldyou": ("🤔 ជ្រើសរើស", "🤔 ", [f"ជ្រើសរើស៖ {a} ឬ {b}?" for a, b in itertools.combinations(WOULD_OPT, 2)],
                 "សំណួរ «ជ្រើសរើស A ឬ B» កំប្លែងៗ"),
    "roast": ("🔥 Roast", "", ROASTS, None),
    "compliment": ("💖 សរសើរ", "", COMPLIMENTS, None),
    "hello": ("👋 សួស្តី", "", HELLOS, None),
}


FUN_WORDS = {"កំប្លែង": "joke", "ប្រស្នា": "riddle", "ចំណេះដឹង": "fact", "ពាក្យពេចន៍": "quote",
             "truth": "truth", "dare": "dare", "ជ្រើសរើស": "wouldyou", "roast": "roast",
             "សរសើរ": "compliment", "សួស្តី": "hello"}


def item_id(item):
    return hashlib.md5(str(item).encode()).hexdigest()[:10]


async def refill(kind, pool):
    """សុំ AI បង្កើតមាតិកាថ្មី ពេលជិតអស់"""
    what = FUN[kind][3]
    if not AI_KEY or not what:
        return []
    sample = json.dumps(random.sample(pool, min(8, len(pool))), ensure_ascii=False)
    r = await ai(f"បង្កើត{what} ថ្មី ១០ ជាភាសាខ្មែរ មិនដូចឧទាហរណ៍ទាំងនេះ៖ {sample}\n"
                 "ឆ្លើយតែ JSON array ប៉ុណ្ណោះ", system="អ្នកបង្កើតមាតិកាកម្សាន្តសមរម្យ។", max_tokens=3000)
    try:
        items = json.loads(re.search(r"\[.*\]", r, re.S).group())
    except Exception:
        return []
    if kind == "riddle":
        return [list(x) for x in items if isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)]
    return [x.strip() for x in items if isinstance(x, str) and x.strip()]


async def next_item(chat_id, kind):
    """ជ្រើសមួយដែលក្រុមនេះមិនទាន់ឃើញ"""
    extra = DATA.setdefault("extra", {}).setdefault(kind, [])
    pool = FUN[kind][2] + extra
    used = DATA.setdefault("used", {}).setdefault(str(chat_id), {}).setdefault(kind, [])
    seen = set(used)
    fresh = [x for x in pool if item_id(x) not in seen]
    if len(fresh) <= 1:
        have = {item_id(x) for x in pool}
        for x in await refill(kind, pool):
            if item_id(x) not in have:
                extra.append(x)
                fresh.append(x)
                have.add(item_id(x))
    if not fresh:  # អស់មែនទែន៖ ចាប់ជុំថ្មី ដោយមិនយកអាចុងក្រោយភ្លាមៗ
        last = used[-1] if used else None
        used.clear()
        fresh = [x for x in pool if item_id(x) != last]
    item = random.choice(fresh)
    used.append(item_id(item))
    save()
    return item


async def play(u, c, kind):
    chat_id = u.effective_chat.id
    item = await next_item(chat_id, kind)
    reply = u.message.reply_to_message if u.message else None
    who = reply.from_user if reply and reply.from_user else u.effective_user
    head = FUN[kind][1]
    if kind == "riddle":
        q, ans = item
        await set_answer(u, c, ans, "riddle")
        text = f"{head}{q}\n(ឆ្លើយក្នុងក្រុមបាន! ឬ /reveal)"
    else:
        text = head + item.replace("{n}", who.full_name)
    await c.bot.send_message(chat_id, text)


def fun_menu():
    b = [InlineKeyboardButton(v[0], callback_data=f"fun:{k}") for k, v in FUN.items()]
    b.append(InlineKeyboardButton("🎰 ចៃដន្យ", callback_data="fun:random"))
    return InlineKeyboardMarkup([b[i:i + 2] for i in range(0, len(b), 2)])


async def fun_cmd(u, c):
    word = " ".join(c.args or []).strip().lower()  # /fun ប្រស្នា
    if word:
        kind = FUN_WORDS.get(word) or (word if word in FUN else None)
        if word == "ចៃដន្យ":
            kind = random.choice(list(FUN))
        if kind:
            return await play(u, c, kind)
    await u.effective_chat.send_message("🎉 ចង់លេងអី? ចុចជ្រើសបានតាមចិត្ត\n💡 ឬវាយ៖\n/fun ប្រស្នា\n/fun សរសើរ\n/fun កំប្លែង\n/fun ចំណេះដឹង", reply_markup=fun_menu())


async def fun_button(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q, chat = u.callback_query, u.effective_chat
    allowed = allowed_chat_ids()
    if chat.type != "private" and allowed and chat.id not in allowed:
        return await q.answer()
    await q.answer()
    kind = q.data.split(":")[1]
    if kind == "random":
        kind = random.choice(list(FUN))
    if kind in FUN:
        await play(u, c, kind)
    else:
        await fun_cmd(u, c)


async def hello(u, c): await play(u, c, "hello")
async def joke(u, c): await play(u, c, "joke")
async def riddle(u, c): await play(u, c, "riddle")
async def quote(u, c): await play(u, c, "quote")
async def fact(u, c): await play(u, c, "fact")
async def truth(u, c): await play(u, c, "truth")
async def dare(u, c): await play(u, c, "dare")
async def wouldyou(u, c): await play(u, c, "wouldyou")
async def roast(u, c): await play(u, c, "roast")
async def compliment(u, c): await play(u, c, "compliment")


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


def foreign_char(ch):
    """តួអក្សរនៃភាសាផ្សេង (មិនមែនខ្មែរ ឬអង់គ្លេស)"""
    if ord(ch) < 128 or "\u1780" <= ch <= "\u17ff" or "\u19e0" <= ch <= "\u19ff":
        return False
    if unicodedata.category(ch)[0] not in "LM":
        return False
    return not unicodedata.name(ch, "").startswith(("LATIN", "KHMER", "COMBINING", "VARIATION", "MODIFIER"))


def is_clean(text):
    return not any(foreign_char(ch) for ch in text)


def strip_foreign(text):
    return "".join(ch for ch in text if not foreign_char(ch))


async def to_km(text):
    if any("\u1780" <= ch <= "\u17ff" for ch in text):
        return strip_foreign(text)
    try:
        d = await get_json("https://api.mymemory.translated.net/get", q=text[:450], langpair="en|km")
        out = d["responseData"]["translatedText"]
        # បើបកប្រែខូច (លាយភាសាផ្សេង ឬអស់ quota) ប្រើអង់គ្លេសដើមវិញ
        if out and str(d.get("responseStatus", 200)) == "200" and is_clean(out):
            return out
    except Exception:
        pass
    return strip_foreign(text)


async def ai_news(prompt, system=SYSTEM):
    """សង្ខេបព័ត៌មានដោយ AI ដែលអនុញ្ញាតតែខ្មែរ និងអង់គ្លេស"""
    system += " សរសេរតែភាសាខ្មែរ ឈ្មោះបរទេសសរសេរជាអង់គ្លេស ហាមប្រើអក្សរភាសាផ្សេងទាំងអស់។"
    for _ in range(2):
        r = await ai(prompt, system=system)
        if not r or is_clean(r):
            return r
    return strip_foreign(r)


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
        r = await ai_news(prompt)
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


def news_date(raw):
    try:
        t = parsedate_to_datetime(raw).astimezone(TZ)
    except Exception:
        return "មិនបញ្ជាក់ថ្ងៃ"
    return f"{kh_num(t.day)} {KH_MONTHS[t.month - 1]} {kh_num(t.year)} ម៉ោង {t:%H:%M}"


async def sport(u, c):
    today = dt.datetime.now(TZ).date()
    try:
        root = ET.fromstring(await get_text("https://feeds.bbci.co.uk/sport/rss.xml"))
        items = root.findall(".//item")[:6]
        titles = await asyncio.gather(*[to_km((i.findtext("title") or "").strip()) for i in items])
        body = "\n\n".join(f"🗓 {news_date(i.findtext('pubDate') or '')}\n• {t}" for i, t in zip(items, titles))
    except Exception as e:
        print(f"[កីឡា] {e!r}")
        body = "មិនអាចទាញព័ត៌មានបានទេ 😢"
    await u.message.reply_text(
        fit(f"⚽ ព័ត៌មានកីឡា\n📅 {kh_date_text(today).splitlines()[0]}\n\n{body}"
            "\n\n🔗 លទ្ធផល៖\nSoccerway: https://www.soccerway.com/\n"
            "Thscore: https://www.thscore.com/\nNowGoal: https://www.nowgoal.com/"),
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
FOREVER = 0x7FFFFFFF  # live location គ្មានកំណត់ពេល


async def share_location_cmd(u, c):
    WAIT_SHARE[(u.effective_chat.id, u.effective_user.id)] = dt.datetime.now(dt.timezone.utc)
    await u.message.reply_text(
        "📍 សូមចែករំលែកទីតាំងរបស់អ្នក ក្នុង ៥ នាទី៖\n"
        "ចុច 📎 → Location → Send Current Location")


def maps_url(dest):
    """តំណ Google Maps ពីទីតាំងអ្នកចុច ទៅកាន់ dest"""
    return f"https://www.google.com/maps/dir/?api=1&destination={url_quote(dest)}&travelmode=driving"


def pos(lat, lon):
    return f"{lat:.6f},{lon:.6f}"


def live_seconds(loc):
    p = loc.live_period
    return p.total_seconds() if hasattr(p, "total_seconds") else p


def meet_data(c):
    return c.chat_data.setdefault("meet", {"card": None, "waiting": {}, "left": set(), "edited": 0})


def live_card(c):
    """អត្ថបទ និងប៊ូតុងនៃកាត Live រួមរបស់ក្រុម"""
    meet, lives, now = meet_data(c), c.chat_data.setdefault("live", {}), time.time()
    for uid, v in list(lives.items()):
        if v["until"] and v["until"] <= now:
            lives.pop(uid)
    lines = ["👥 Live Location រួមគ្នា", ""]
    lines += [f"🔴 {v['name']}" for v in lives.values()]
    lines += [f"⏳ {name} (រង់ចាំចែកទីតាំង)" for uid, name in meet["waiting"].items() if uid not in lives]
    if len(lines) == 2:
        lines.append("មិនទាន់មានអ្នកចូលរួមទេ")
    lines += ["", "ចូលរួម៖ 📎 → Location → Share My Live Location",
              f"🕒 {dt.datetime.now(TZ):%H:%M:%S}"]
    buttons = [[InlineKeyboardButton("✋ ចូលរួម", callback_data="live:join"),
                InlineKeyboardButton("🚪 ចាកចេញ", callback_data="live:leave")]]
    buttons += [[InlineKeyboardButton(f"📍 ទៅរក {v['name']}", url=maps_url(v["dest"]))]
                for v in list(lives.values())[:20]]
    buttons.append([InlineKeyboardButton("🔄 ធ្វើបច្ចុប្បន្នភាព", callback_data="live:refresh")])
    return fit("\n".join(lines)), InlineKeyboardMarkup(buttons)


async def post_live_card(c, chat_id):
    text, markup = live_card(c)
    card = await c.bot.send_message(chat_id, text, reply_markup=markup)
    meet_data(c).update(card=card.message_id, edited=time.time())


async def update_live_card(c, chat_id, force=False):
    meet = meet_data(c)
    if not meet["card"]:
        return await post_live_card(c, chat_id)
    if not force and time.time() - meet["edited"] < 30:  # ដែនកំណត់ Telegram
        return
    meet["edited"] = time.time()
    text, markup = live_card(c)
    try:
        await c.bot.edit_message_text(text, chat_id, meet["card"], reply_markup=markup)
    except Exception as e:
        if "not found" in str(e).lower():  # កាតត្រូវបានលុប
            await post_live_card(c, chat_id)
        else:
            print(f"[live] {e!r}")


async def on_live(u, c):
    msg, user = u.effective_message, u.effective_user
    loc, meet = msg.location, meet_data(c)
    lives = c.chat_data.setdefault("live", {})
    if not loc.live_period:  # ឈប់ចែករំលែក
        if lives.get(user.id, {}).get("msg_id") == msg.message_id:
            lives.pop(user.id)
            meet["waiting"].pop(user.id, None)
            await update_live_card(c, msg.chat_id, force=True)
        return
    if not u.edited_message:  # ចែកថ្មី = ចង់ចូលរួមម្តងទៀត
        meet["left"].discard(user.id)
    elif user.id in meet["left"]:
        return
    seconds = live_seconds(loc)
    until = None if seconds >= FOREVER else msg.date.timestamp() + seconds
    is_new = lives.get(user.id, {}).get("msg_id") != msg.message_id
    lives[user.id] = {"msg_id": msg.message_id, "name": user.full_name,
                      "dest": pos(loc.latitude, loc.longitude), "until": until}
    meet["waiting"].pop(user.id, None)
    await update_live_card(c, msg.chat_id, force=is_new)


async def live_cmd(u, c):
    await post_live_card(c, u.effective_chat.id)


async def live_button(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q, chat, user = u.callback_query, u.effective_chat, u.effective_user
    allowed = allowed_chat_ids()
    if chat.type != "private" and allowed and chat.id not in allowed:
        return await q.answer()
    meet, lives = meet_data(c), c.chat_data.setdefault("live", {})
    meet["card"] = q.message.message_id
    action = q.data.split(":")[1]
    if action == "join":
        meet["left"].discard(user.id)
        if user.id in lives:
            await q.answer("អ្នកបានចូលរួមរួចហើយ ✅")
        else:
            meet["waiting"][user.id] = user.full_name
            await q.answer("✅ ជំហានបន្ទាប់៖ ចុច 📎 → Location → Share My Live Location ក្នុងក្រុមនេះ",
                           show_alert=True)
    elif action == "leave":
        meet["left"].add(user.id)
        meet["waiting"].pop(user.id, None)
        lives.pop(user.id, None)
        await q.answer("បានដកឈ្មោះចេញ។ ដើម្បីឈប់ចែកទីតាំង សូមចុច Stop Sharing ផងដែរ",
                       show_alert=True)
    else:
        await q.answer("បានធ្វើបច្ចុប្បន្នភាព")
    await update_live_card(c, chat.id, force=True)


async def on_location(u: Update, c: ContextTypes.DEFAULT_TYPE):
    msg = u.effective_message
    if not msg or not u.effective_user:
        return
    loc = msg.location
    if u.edited_message:  # ការផ្លាស់ទីរបស់ live location
        return await on_live(u, c)
    key = (u.effective_chat.id, u.effective_user.id)
    now = dt.datetime.now(dt.timezone.utc)
    w = WAIT_LOC.pop(key, None)
    sh = WAIT_SHARE.pop(key, None)
    if w and (now - w).total_seconds() <= 300:
        try:
            await msg.reply_text(await weather_at(loc.latitude, loc.longitude))
        except Exception as e:
            print(f"[អាកាសធាតុ] ទីតាំងបរាជ័យ: {e!r}")
            await msg.reply_text("មិនអាចទាញអាកាសធាតុបានទេ 😢")
        return
    if loc.live_period:
        return await on_live(u, c)
    if sh and (now - sh).total_seconds() <= 300:
        link = await short_url(f"https://maps.google.com/?q={loc.latitude:.5f},{loc.longitude:.5f}")
        await msg.reply_text(
            f"📍 {u.effective_user.full_name} បានចែករំលែកទីតាំង\n"
            f"🗺 {link}",
            disable_web_page_preview=True)


EX_CURRENCIES = [("KHR", "🇰🇭", "រៀលកម្ពុជា"), ("THB", "🇹🇭", "បាតថៃ"), ("VND", "🇻🇳", "ដុងវៀតណាម"),
                 ("SGD", "🇸🇬", "ដុល្លារសិង្ហបុរី"), ("LAK", "🇱🇦", "គីបឡាវ"),
                 ("MMK", "🇲🇲", "ក្យាត់មីយ៉ាន់ម៉ា"), ("IDR", "🇮🇩", "រូពីអ៊ីនដូនេស៊ី")]
EX_TWO_DEC = ("THB", "SGD")


async def exchange(u, c):
    try:
        data = await get_json("https://open.er-api.com/v6/latest/USD")
        r = data["rates"]
    except Exception:
        return await u.message.reply_text("មិនអាចទាញអត្រាប្តូរប្រាក់បានទេ 😢 សូមព្យាយាមម្តងទៀតពេលក្រោយ")
    lines = ["💱 អត្រាប្តូរប្រាក់ (១ ដុល្លារអាមេរិក 🇺🇸 ស្មើនឹង)", ""]
    for code, flag, name in EX_CURRENCIES:
        if code in r:
            dec = 2 if code in EX_TWO_DEC else 0
            lines.append(f"{flag} {name} ({code})៖ {r[code]:,.{dec}f}")
        else:
            lines.append(f"{flag} {name} ({code})៖ មិនមានទិន្នន័យ")
    ts = data.get("time_last_update_unix")
    if ts:
        lines += ["", f"🕒 ធ្វើបច្ចុប្បន្នភាព៖ {dt.datetime.fromtimestamp(ts, TZ):%d-%m-%Y %H:%M}"]
    lines += ["💡 បម្លែងផ្ទាល់៖ /convert 100 USD THB"]
    await u.message.reply_text("\n".join(lines))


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
    now = dt.datetime.now(TZ)
    out = ["💰 តម្លៃមាស ផ្លាសទីន និងប្រាក់",
           f"📅 {kh_date_text(now.date()).splitlines()[0]} ម៉ោង {now:%H:%M}", f"💱 1 USD = {khr:,.0f} រៀល"]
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
    await u.message.reply_text(fit("📖 " + (" ".join(st) if st else "រឿងនៅទទេ! វាយ /story <ប្រយោគ> ដើម្បីចាប់ផ្តើម")))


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
        await u.message.reply_text(fit(f"🌐 {names[src]} ➜ {names[target]}\n{out}"))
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
        if isinstance(n.op, ast.Pow) and (abs(r) > 100 or abs(l) > 10**6):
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
    dec = 0 if b in ("KHR", "VND", "JPY", "IDR", "MMK", "LAK") else 2
    await u.message.reply_text(f"💱 {v:,.{0 if v == int(v) else 2}f} {a} = {res:,.{dec}f} {b}")


async def _fire(ctx: ContextTypes.DEFAULT_TYPE):
    await ctx.bot.send_message(ctx.job.chat_id, ctx.job.data)


async def remind(u, c):
    try:
        mins = float(c.args[0])
        if not 0 < mins <= 10080:
            raise ValueError
        text = " ".join(c.args[1:]) or "ដល់ពេលហើយ!"
        c.job_queue.run_once(_fire, mins * 60, chat_id=u.effective_chat.id,
                             data=f"⏰ {u.effective_user.full_name}: {text}")
        await u.message.reply_text(f"✅ នឹងរំលឹកក្នុង {mins:g} នាទី")
    except Exception:
        await u.message.reply_text("ប្រើ /remind <នាទី> <អត្ថបទ>")


async def timer(u, c):
    try:
        s = int(c.args[0])
        if not 0 < s <= 86400:
            raise ValueError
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
    await u.message.reply_text(fit(r) if r else f"📝 មានសារ {len(h)} ក្នុងអង្គចងចាំ (ត្រូវការ ANTHROPIC_API_KEY ដើម្បីសង្ខេប)")


async def short_url(long):
    """បង្រួមតំណឱ្យខ្លីបំផុត (is.gd ខ្លីជាង បើមិនបានសាក TinyURL)"""
    for api, params in (("https://is.gd/create.php", {"format": "simple", "url": long}),
                        ("https://tinyurl.com/api-create.php", {"url": long})):
        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as cl:
                r = await cl.get(api, params=params, headers=HEADERS)
                r.raise_for_status()
                t = r.text.strip()
                if t.startswith("http") and len(t) < len(long):
                    return t
        except Exception:
            continue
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


SEARCH_SYSTEM = (
    "អ្នកជាជំនួយការស្វែងរក។ ស្វែងរកតាមអ៊ីនធឺណិត រួចឆ្លើយជាភាសាដែលអ្នកសួរប្រើ។ "
    "ឆ្លើយចំតែអ្វីដែលបានសួរ៖ គោរពគ្រប់លក្ខខណ្ឌក្នុងសំណួរ (ពេលវេលា ទីកន្លែង ចំនួន តម្លៃ ។ល។) "
    "បើសួររឿងរ៉ាវ ឬប្រវត្តិ ចូររៀបរាប់តែរឿងនោះតាមលំដាប់។ "
    "មិនបន្ថែមព័ត៌មានដែលមិនបានសួរ មិនសួរបន្ត មិនដាក់តំណ មិនប្រើ Markdown។ "
    "បើរកមិនឃើញ ឬមិនប្រាកដ ចូរប្រាប់ត្រង់ៗ កុំស្មាន។")


async def ai_search(q):
    """ស្វែងរកតាមវេបដោយ AI។ ត្រឡប់ (ចម្លើយ, [(ចំណងជើង, តំណ)])"""
    if not AI_KEY:
        return None, []
    system = SEARCH_SYSTEM + f" ថ្ងៃនេះគឺ {dt.datetime.now(TZ):%Y-%m-%d}។"
    try:
        async with httpx.AsyncClient(timeout=90) as cl:
            if AI_PROVIDER == "gemini":
                r = await cl.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{AI_MODEL}:generateContent",
                    headers={"x-goog-api-key": AI_KEY},
                    json={"systemInstruction": {"parts": [{"text": system}]},
                          "contents": [{"role": "user", "parts": [{"text": q}]}],
                          "tools": [{"google_search": {}}],
                          "generationConfig": {"maxOutputTokens": 4000}})
            else:
                r = await cl.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01"},
                    json={"model": AI_MODEL, "max_tokens": 4000, "system": system,
                          "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}],
                          "messages": [{"role": "user", "content": q}]})
        r.raise_for_status()
        data = r.json()
        sources = {}
        if AI_PROVIDER == "gemini":
            cand = data["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"])
            for g in cand.get("groundingMetadata", {}).get("groundingChunks", []):
                w = g.get("web", {})
                if w.get("uri"):
                    sources[w["uri"]] = w.get("title") or "ប្រភព"
        else:
            blocks = data.get("content", [])
            # យកតែអត្ថបទក្រោយការស្វែងរកចុងក្រោយ (រំលងសារ "ខ្ញុំនឹងស្វែងរក...")
            last = max((i for i, x in enumerate(blocks) if x.get("type") == "web_search_tool_result"), default=-1)
            answer = [x for x in blocks[last + 1:] if x.get("type") == "text"]
            text = "".join(x.get("text", "") for x in answer)
            for x in answer:
                for ct in x.get("citations") or []:
                    if ct.get("url"):
                        sources[ct["url"]] = ct.get("title") or "ប្រភព"
        return text.strip() or None, [(t, url) for url, t in sources.items()][:3]
    except Exception as e:
        print(f"[ស្វែងរក] {e!r}")
        return None, []


async def search(u, c):
    q = args_text(c) or ((u.message.reply_to_message.text or "") if u.message.reply_to_message else "")
    if not q:
        return await u.message.reply_text("ប្រើ៖ /search <សំណួរ>\nឧទាហរណ៍: /search ប្រវត្តិអង្គរវត្តដោយសង្ខេប")
    await u.effective_chat.send_action("typing")
    text, sources = await ai_search(q)
    if text:
        buttons = [[InlineKeyboardButton(f"🔗 {t[:40]}", url=url)] for t, url in sources]
        return await u.message.reply_text(fit(f"🔎 {text}"), disable_web_page_preview=True,
                                          reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)
    # បម្រុង៖ Wikipedia លទ្ធផលតែមួយដែលត្រូវបំផុត
    try:
        results = await wiki_results("km", q, 1) or await wiki_results("en", q, 1)
    except Exception:
        results = []
    if not results:
        return await u.message.reply_text("រកមិនឃើញចម្លើយសម្រាប់សំណួរនេះទេ 😢")
    title, extract, link = results[0]
    await u.message.reply_text(
        f"📚 {title}\n{extract}", disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔗 អានបន្ថែម", url=link)]]))


def friendly_ai_error(msg):
    """បំលែងសារបច្ចេកទេសវែងៗ ឱ្យខ្លី និងយល់ងាយ"""
    if not msg:
        return msg
    low = msg.lower()
    if "429" in msg or "quota" in low or "rate limit" in low or "rate_limit" in low:
        return "ប្រើលើសកំណត់ (quota) ហើយ សូមរង់ចាំបន្តិច ឬបន្ថែម billing"
    if "401" in msg or "403" in msg or "api key not valid" in low or "invalid x-api-key" in low or "permission" in low:
        return "API key មិនត្រឹមត្រូវ ឬមិនមានសិទ្ធិប្រើ សូមពិនិត្យ Variables"
    if "404" in msg or "not found" in low:
        return "ឈ្មោះ model មិនត្រឹមត្រូវ សូមពិនិត្យ AI_MODEL"
    if "credit balance" in low or "billing" in low:
        return "គណនីអស់ balance សូមបញ្ចូល credit ឬ billing"
    if "timeout" in low or "connect" in low:
        return "ការភ្ជាប់យឺត ឬអស់ពេល សូមសាកល្បងម្តងទៀត"
    if "មិនទាន់កំណត់" in msg:
        return msg
    return "បញ្ហាបច្ចេកទេសមិនស្គាល់ សូមសាកល្បងម្តងទៀត"


async def ask(u, c):
    q = args_text(c) or (u.message.reply_to_message.text if u.message.reply_to_message else "")
    if not q:
        return await u.message.reply_text("ប្រើ៖ /ask <សំណួរ>")
    await u.effective_chat.send_action("typing")
    r = await ai(q)
    link = await short_url("https://google.com/search?q=" + url_quote(q[:150]))
    if r:
        body = f"💬 {r}\n\n🔎 {link}"
    else:
        why = f"\n🛠 មូលហេតុ៖ {friendly_ai_error(LAST_AI_ERROR)}" if LAST_AI_ERROR else ""
        body = f"🤖 មិនមានការតភ្ជាប់ AI ទេ{why}\n\n🔎 {link}"
    await u.message.reply_text(fit(body), disable_web_page_preview=True)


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
    chat_id = u.effective_chat.id
    humans = [m for m in u.message.new_chat_members if not m.is_bot]
    if not humans:
        return
    try:
        added_by_admin = u.effective_user.id not in {m.id for m in humans} and await is_admin(u, c)
    except Exception:
        added_by_admin = False
    if not added_by_admin:
        if enabled(chat_id, "raid"):
            now = time.time()
            joins = [t for t in RECENT_JOINS.get(chat_id, []) if now - t <= RAID_WINDOW]
            joins += [now] * len(humans)
            RECENT_JOINS[chat_id] = joins
            if len(joins) >= RAID_JOINS:
                await lock_chat(c.bot, chat_id, "មានសមាជិកចូលច្រើនខុសធម្មតា")
        if str(chat_id) in DATA.get("locks", {}):  # ពេល lockdown មិនទទួលសមាជិកថ្មី
            for m in humans:
                try:
                    await c.bot.ban_chat_member(chat_id, m.id, until_date=dt.datetime.now(dt.timezone.utc)
                                                + dt.timedelta(seconds=LOCK_SECONDS))
                except Exception as e:
                    print(f"[lockdown] {e!r}")
            return
    for m in humans:
        if added_by_admin or not enabled(chat_id, "captcha") or not await start_captcha(c.bot, chat_id, m):
            await send_welcome(c.bot, chat_id, m)


async def send_welcome(bot, chat_id, user):
    t = DATA["welcome"].get(str(chat_id), "សូមស្វាគមន៍ {name} មកកាន់ក្រុម! 🎉 វាយ /rules មើលច្បាប់")
    await bot.send_message(chat_id, html.escape(t).replace("{name}", user.mention_html()), parse_mode="HTML")


async def birthday(u, c):
    cid = str(u.effective_chat.id)
    b = DATA["birthdays"].setdefault(cid, {})
    if c.args:
        try:
            d, m = args_text(c).split("-")
            dt.date(2000, int(m), int(d))
            b[str(u.effective_user.id)] = {"name": u.effective_user.full_name, "date": f"{int(d):02d}-{int(m):02d}"}
            save()
            return await u.message.reply_text("🎂 បានកត់ត្រាថ្ងៃកំណើតរបស់អ្នក!")
        except Exception:
            return await u.message.reply_text("ប្រើ /birthday DD-MM (ឧ. /birthday 15-04)")
    await u.message.reply_text("🎂 ថ្ងៃកំណើតសមាជិក\n" + ("\n".join(f"• {v['name']}: {v['date']}" for v in b.values())
                                                     or "មិនទាន់មាន! វាយ /birthday DD-MM"))


async def admin_list(u, c):
    a = await c.bot.get_chat_administrators(u.effective_chat.id)
    await u.message.reply_text("👮 អ្នកគ្រប់គ្រង\n" + "\n".join(
        f"• {x.user.full_name}" + (f" (@{x.user.username})" if x.user.username else "") for x in a if not x.user.is_bot))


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
    target = reply_target(u, c)
    if not target:
        return await u.message.reply_text("Reply សមាជិកដែលចង់ព្រមាន")
    uid, name = target
    n, muted = await add_warning(c.bot, u.effective_chat.id, uid)
    await u.message.reply_text(f"⚠️ {name} ត្រូវបានព្រមាន ({n}/3)"
                               + ("\n🔇 បិទសំឡេង ១ ម៉ោង (ព្រមាន ៣ ដង)" if muted else ""))


async def mute(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    target = reply_target(u, c)
    if not target:
        return await u.message.reply_text("Reply សមាជិក រួចវាយ /mute <នាទី>")
    uid, name = target
    mins = min(max(int(c.args[0]), 1), 43200) if c.args and c.args[0].isdigit() else 10
    try:
        await c.bot.restrict_chat_member(u.effective_chat.id, uid,
                                         ChatPermissions(can_send_messages=False),
                                         until_date=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=mins))
        await u.message.reply_text(f"🔇 {name} ត្រូវបានបិទសំឡេង {mins} នាទី")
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


async def khmer_news_block(n=4):
    items = []
    for _, url in KH_FEEDS:
        try:
            items += await feed_items(url, n)
        except Exception as e:
            print(f"[ព័ត៌មានខ្មែរ] មិនអាចទាញ {url}: {e!r}")
    if not items:
        return ""
    body = None
    if AI_KEY:
        body = await ai_news("សង្ខេបព័ត៌មានខាងក្រោមជាភាសាខ្មែរ ជាចំណុចខ្លីៗ ៤ ចំណុច ចំណុចមួយមួយប្រយោគ "
                        "ផ្អែកតែលើអត្ថបទនេះ មិនដាក់តំណ៖\n" + "\n".join(f"- {t}. {d}" for t, d in items[:n]),
                        system="អ្នកជាអ្នកសង្ខេបព័ត៌មានដោយអព្យាក្រឹត។")
    if not body:
        body = "\n".join(f"• {strip_foreign(t)}" for t, _ in items[:n])
    return "\n🇰🇭 ព័ត៌មានខ្មែរ\n" + body[:1200]


async def build_daily(chat_id):
    doy = dt.datetime.now(TZ).timetuple().tm_yday
    g = GREETINGS[doy % len(GREETINGS)]
    b = BLESSINGS[doy % len(BLESSINGS)]
    parts = [g, "សូមស្វាគមន៍សមាជិកទាំងអស់ 🎉 " + b, "", "💬 " + random.choice(QUOTES)]
    try:
        today = dt.datetime.now(TZ).date()
        label, emoji, phase, sil, _ = lunar_at(today)
        animal_sak, be = khmer_year_text(today)
        cal_lines = [f"🗓 {kh_date_text(today).splitlines()[0]}", f"{animal_sak} • {be}",
                     f"{emoji} ចន្ទគតិ៖ {label}"]
        h = holiday_on(today)
        if h:
            cal_lines.append(f"🎌 ថ្ងៃនេះជាថ្ងៃឈប់សម្រាក៖ {HOLIDAY_INFO[h['key']][0]}")
        else:
            nh = upcoming_holiday(today)
            if nh:
                cal_lines.append(f"⏭ បុណ្យបន្ទាប់៖ {HOLIDAY_INFO[nh['key']][0]} "
                                 f"(នៅសល់ {kh_num((nh['start'] - today).days)} ថ្ងៃ)")
        parts.append("\n" + "\n".join(cal_lines))
    except Exception:
        pass
    kh = await khmer_news_block()
    if kh:
        parts.append(kh)
    try:
        items = await rss("https://feeds.bbci.co.uk/news/world/rss.xml", 3)
        titles = await asyncio.gather(*[to_km(t) for t, _ in items])
        parts.append("\n🌍 ព័ត៌មានអន្តរជាតិ\n" + "\n".join(f"• {t}" for t in titles))
    except Exception:
        pass
    today_s = dt.datetime.now(TZ).strftime("%d-%m")
    bd = [v["name"] for v in DATA["birthdays"].get(str(chat_id), {}).values() if v["date"] == today_s]
    if bd:
        parts.append("\n🎂 ជូនពរថ្ងៃកំណើត: " + ", ".join(bd) + " 🎉")
    return fit("\n".join(parts))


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


# ---------------------------------------------------------------- ថ្ងៃឈប់សម្រាក និងប្រតិទិនខ្មែរ
HOLIDAY_INFO = {
    "newyear": ("ទិវាចូលឆ្នាំសកល", "ការចាប់ផ្តើមឆ្នាំថ្មីតាមគ្រិស្តសករាជ"),
    "victory": ("ទិវាជ័យជម្នះលើរបបប្រល័យពូជសាសន៍", "រំលឹកថ្ងៃទី ៧ មករា ១៩៧៩"),
    "women": ("ទិវានារីអន្តរជាតិ", "ទិវាគោរពសិទ្ធិ និងតម្លៃរបស់ស្ត្រី"),
    "kny": ("បុណ្យចូលឆ្នាំថ្មីប្រពៃណីជាតិ", "៣ ថ្ងៃ៖ មហាសង្ក្រាន្ត វារៈវ័នបត និងវារៈឡើងស័ក"),
    "labour": ("ទិវាពលកម្មអន្តរជាតិ", "ទិវាគោរពសិទ្ធិកម្មករ និងនិយោជិត"),
    "labour_visak": ("ទិវាពលកម្មអន្តរជាតិ និងពិធីបុណ្យវិសាខបូជា",
                     "ឆ្នាំនេះបុណ្យវិសាខបូជាធ្លាក់ត្រូវថ្ងៃតែមួយជាមួយទិវាពលកម្ម"),
    "visak": ("ពិធីបុណ្យវិសាខបូជា", "រំលឹកការប្រសូត ការត្រាស់ដឹង និងការបរិនិព្វានរបស់ព្រះពុទ្ធ"),
    "plough": ("ព្រះរាជពិធីច្រត់ព្រះនង្គ័ល", "ពិធីចាប់ផ្តើមរដូវភ្ជួររាស់ និងព្យាករណ៍ផលដំណាំប្រចាំឆ្នាំ"),
    "king": ("ព្រះរាជពិធីបុណ្យចម្រើនព្រះជន្មព្រះមហាក្សត្រ",
             "ព្រះករុណា ព្រះបាទសម្តេចព្រះបរមនាថ នរោត្តម សីហមុនី (១៤ ឧសភា)"),
    "queenmother": ("ព្រះរាជពិធីបុណ្យចម្រើនព្រះជន្មព្រះវររាជមាតា",
                    "សម្តេចព្រះមហាក្សត្រី នរោត្តម មុនិនាថ សីហនុ (១៨ មិថុនា)"),
    "constitution": ("ទិវារដ្ឋធម្មនុញ្ញ", "រំលឹកការប្រកាសប្រើរដ្ឋធម្មនុញ្ញ ថ្ងៃទី ២៤ កញ្ញា ១៩៩៣"),
    "pchum": ("ពិធីបុណ្យភ្ជុំបិណ្ឌ", "៣ ថ្ងៃ៖ បុណ្យឧទ្ទិសកុសលដល់ញាតិការ និងបុព្វការីជន"),
    "sihanouk": ("ទិវាគោរពព្រះវិញ្ញាណក្ខន្ធព្រះបរមរតនកោដ្ឋ",
                 "ព្រះបាទសម្តេចព្រះ នរោត្តម សីហនុ ព្រះវររាជបិតាឯករាជ្យជាតិ (១៥ តុលា)"),
    "coronation": ("ព្រះរាជពិធីគ្រងព្រះបរមសិរីរាជសម្បត្តិ", "រំលឹកការគ្រងរាជ្យព្រះមហាក្សត្រ ថ្ងៃទី ២៩ តុលា ២០០៤"),
    "independence": ("ពិធីបុណ្យឯករាជ្យជាតិ", "រំលឹកថ្ងៃកម្ពុជាទទួលឯករាជ្យ ៩ វិច្ឆិកា ១៩៥៣"),
    "water": ("ព្រះរាជពិធីបុណ្យអុំទូក បណ្តែតប្រទីប សំពះព្រះខែ និងអកអំបុក",
              "៣ ថ្ងៃ៖ ប្រណាំងទូកង៉ែ បណ្តែតប្រទីប និងសំពះព្រះខែ"),
    "peace": ("ទិវាសន្តិភាពនៅកម្ពុជា", "រំលឹកការបញ្ចប់សង្គ្រាម និងការរួបរួមជាតិ (២៩ ធ្នូ)"),
}

# (ខែ, ថ្ងៃចាប់ផ្តើម, ចំនួនថ្ងៃ, កូដ) យោងអនុក្រឹត្យរាជរដ្ឋាភិបាលនីមួយៗ
HOLIDAY_DATA = {
    2026: [(1, 1, 1, "newyear"), (1, 7, 1, "victory"), (3, 8, 1, "women"), (4, 14, 3, "kny"),
           (5, 1, 1, "labour_visak"), (5, 5, 1, "plough"), (5, 14, 1, "king"),
           (6, 18, 1, "queenmother"), (9, 24, 1, "constitution"), (10, 10, 3, "pchum"),
           (10, 15, 1, "sihanouk"), (10, 29, 1, "coronation"), (11, 9, 1, "independence"),
           (11, 23, 3, "water"), (12, 29, 1, "peace")],
    2027: [(1, 1, 1, "newyear"), (1, 7, 1, "victory"), (3, 8, 1, "women"), (4, 14, 3, "kny"),
           (5, 1, 1, "labour"), (5, 14, 1, "king"), (5, 20, 1, "visak"), (5, 24, 1, "plough"),
           (6, 18, 1, "queenmother"), (9, 24, 1, "constitution"), (9, 29, 3, "pchum"),
           (10, 15, 1, "sihanouk"), (10, 29, 1, "coronation"), (11, 9, 1, "independence"),
           (11, 12, 3, "water"), (12, 29, 1, "peace")],
}
HOLIDAY_FIXED = [(1, 1, 1, "newyear"), (1, 7, 1, "victory"), (3, 8, 1, "women"), (4, 14, 3, "kny"),
                 (5, 1, 1, "labour"), (5, 14, 1, "king"), (6, 18, 1, "queenmother"),
                 (9, 24, 1, "constitution"), (10, 15, 1, "sihanouk"), (10, 29, 1, "coronation"),
                 (11, 9, 1, "independence"), (12, 29, 1, "peace")]
HOLIDAY_APPROX = {(2027, "visak"), (2027, "plough")}  # ថ្ងៃទាយទុក មិនទាន់មានប្រកាសផ្លូវការ


def holidays_for(year):
    """បញ្ជីថ្ងៃឈប់សម្រាករបស់ឆ្នាំ៖ [{start,end,key,approx,days}]"""
    rows = HOLIDAY_DATA.get(year, HOLIDAY_FIXED)
    out = []
    for m, d, n, key in rows:
        s = dt.date(year, m, d)
        out.append({"start": s, "end": s + dt.timedelta(days=n - 1), "key": key, "days": n,
                    "approx": (year, key) in HOLIDAY_APPROX})
    return out


def holiday_on(day):
    for h in holidays_for(day.year):
        if h["start"] <= day <= h["end"]:
            return h
    return None


def next_holiday(day):
    for y in (day.year, day.year + 1):
        for h in holidays_for(y):
            if h["end"] >= day:
                return h
    return None


def upcoming_holiday(day):
    """បុណ្យដែលចាប់ផ្តើមក្រោយថ្ងៃនេះ (មិនរាប់បុណ្យដែលកំពុងប្រារព្ធ)"""
    for y in (day.year, day.year + 1):
        for h in holidays_for(y):
            if h["start"] > day:
                return h
    return None


def hol_range_text(h):
    s, e = h["start"], h["end"]
    if h["days"] == 1:
        return f"{kh_num(s.day)} {KH_MONTHS[s.month - 1]} ({KH_DAYS[s.weekday()]})"
    if s.month == e.month:
        return (f"{kh_num(s.day)}–{kh_num(e.day)} {KH_MONTHS[s.month - 1]} "
                f"({KH_DAYS[s.weekday()]}–{KH_DAYS[e.weekday()]})")
    return (f"{kh_num(s.day)} {KH_MONTHS[s.month - 1]} – {kh_num(e.day)} {KH_MONTHS[e.month - 1]} "
            f"({KH_DAYS[s.weekday()]}–{KH_DAYS[e.weekday()]})")


def holiday_year_text(year, today):
    rows = holidays_for(year)
    total = sum(h["days"] for h in rows)
    nxt = next_holiday(today) if today.year == year else None
    lines = [f"🎌 ថ្ងៃឈប់សម្រាកសាធារណៈនៅកម្ពុជា ឆ្នាំ{kh_num(year)}",
             f"📊 សរុប {kh_num(total)} ថ្ងៃ ({kh_num(len(rows))} បុណ្យ)"]
    if nxt and nxt["start"].year == year:
        name = HOLIDAY_INFO[nxt["key"]][0]
        if nxt["start"] <= today <= nxt["end"]:
            lines.append(f"🎉 ថ្ងៃនេះជាថ្ងៃឈប់សម្រាក៖ {name}")
        else:
            left = (nxt["start"] - today).days
            lines.append(f"⏭ បុណ្យបន្ទាប់៖ {name} (នៅសល់ {kh_num(left)} ថ្ងៃទៀត)")
    lines.append("")
    last_month = 0
    for h in rows:
        if h["start"].month != last_month:
            last_month = h["start"].month
            lines.append(f"━━ ខែ{KH_MONTHS[last_month - 1]} ━━")
        if h["end"] < today:
            mark = "✅"
        elif h["start"] <= today <= h["end"]:
            mark = "🎉"
        elif nxt is not None and h is not None and nxt["key"] == h["key"] and nxt["start"] == h["start"]:
            mark = "👉"
        else:
            mark = "▫️"
        name, detail = HOLIDAY_INFO[h["key"]]
        approx = " (ប្រហាក់ប្រហែល)" if h["approx"] else ""
        lines.append(f"{mark} {hol_range_text(h)}{approx}")
        lines.append(f"   {name}")
        lines.append(f"   ↳ {detail}")
    lines.append("")
    if year in HOLIDAY_DATA:
        src = "យោងអនុក្រឹត្យរាជរដ្ឋាភិបាល និងប្រកាសក្រសួងការងារ"
        if any(h["approx"] for h in rows):
            src += "។ ថ្ងៃដែលមានសញ្ញា (ប្រហាក់ប្រហែល) មិនទាន់មានប្រកាសផ្លូវការ"
        lines.append("📌 " + src)
    else:
        lines.append("📌 ឆ្នាំនេះមិនទាន់មានអនុក្រឹត្យ។ បង្ហាញតែថ្ងៃកំណត់ថេរ ហើយបុណ្យចល័ត (វិសាខបូជា ច្រត់ព្រះនង្គ័ល "
                     "ភ្ជុំបិណ្ឌ អុំទូក) រង់ចាំប្រកាសផ្លូវការ")
    return "\n".join(lines)


MONTH_NAMES = {name: i for i, name in enumerate(KH_MONTHS, 1)}
MONTH_NAMES.update({"ធ្នូរ": 12, "កុម្ភះ": 2})
for _i, _n in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                         "september", "october", "november", "december"), 1):
    MONTH_NAMES[_n] = MONTH_NAMES[_n[:3]] = _i


def holiday_month_text(month, year, today):
    first = dt.date(year, month, 1)
    last = dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
    rows = [h for h in holidays_for(year) if h["start"] <= last and h["end"] >= first]
    lines = [f"🎌 ថ្ងៃឈប់សម្រាក ខែ{KH_MONTHS[month - 1]} ឆ្នាំ{kh_num(year)}", ""]
    for h in rows:
        name, detail = HOLIDAY_INFO[h["key"]]
        mark = "✅" if h["end"] < today else "🎉" if h["start"] <= today else "▫️"
        approx = " (ប្រហាក់ប្រហែល)" if h["approx"] else ""
        lines += [f"{mark} {hol_range_text(h)}{approx}", f"   {name}", f"   ↳ {detail}"]
    if not rows:
        lines.append("ខែនេះគ្មានថ្ងៃឈប់សម្រាកសាធារណៈទេ")
        nxt = next_holiday(last)
        if nxt:
            lines.append(f"⏭ បន្ទាប់៖ {HOLIDAY_INFO[nxt['key']][0]} ({hol_range_text(nxt)})")
    if year not in HOLIDAY_DATA:
        lines += ["", "📌 ឆ្នាំនេះបង្ហាញតែថ្ងៃកំណត់ថេរ"]
    lines += ["", "💡 ខែផ្សេង៖ /holiday Jan ឬ /holiday មករា"]
    return "\n".join(lines)


async def holiday(u, c):
    today = dt.datetime.now(TZ).date()
    month, year, full_year = None, today.year, False
    for word in args_text(c).lower().split():
        word = word.removeprefix("ខែ")
        if word in MONTH_NAMES:
            month = MONTH_NAMES[word]
        elif word.isdecimal() and 1 <= int(word) <= 12:
            month = int(word)
        elif word.isdecimal() and 2000 <= int(word) <= 2100:
            year, full_year = int(word), True
        else:
            return await u.message.reply_text("ប្រើ៖ /holiday Dec | /holiday ធ្នូ | /holiday Jan 2027")
    if full_year and not month:
        return await u.message.reply_text(fit(holiday_year_text(year, today)))
    await u.message.reply_text(fit(holiday_month_text(month or today.month, year, today)))


ANIMALS_CAL = [("ជូត", "🐭"), ("ឆ្លូវ", "🐮"), ("ខាល", "🐯"), ("ថោះ", "🐰"), ("រោង", "🐲"), ("ម្សាញ់", "🐍"),
               ("មមី", "🐴"), ("មមែ", "🐐"), ("វក", "🐵"), ("រកា", "🐔"), ("ច", "🐶"), ("កុរ", "🐷")]
SAKS = ["សំរឹទ្ធិស័ក", "ឯកស័ក", "ទោស័ក", "ត្រីស័ក", "ចត្វាស័ក", "បញ្ចស័ក", "ឆស័ក", "សប្តស័ក", "អដ្ឋស័ក", "នព្វស័ក"]
MOON_EMOJI = ["🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘"]
MOON_NAME = ["ព្រះចន្ទងងឹត (ខែថ្មី)", "ព្រះចន្ទចម្រើនដំបូង", "កន្លះខែកើត", "ព្រះចន្ទជិតពេញវង់",
             "ព្រះចន្ទពេញវង់", "ព្រះចន្ទចាប់ផ្តើមរោយ", "កន្លះខែរោច", "ព្រះចន្ទជិតអស់"]


def khmer_year_text(d):
    """ឆ្នាំសត្វ ស័ក និង ព.ស. (ប្តូរតាមថ្ងៃចូលឆ្នាំខ្មែរ ប្រហាក់ប្រហែល ១៤ មេសា)"""
    ky = d.year if d >= dt.date(d.year, 4, 14) else d.year - 1
    animal, emoji = ANIMALS_CAL[(ky - 4) % 12]
    sak = SAKS[(ky + 2) % 10]
    return f"{emoji} ឆ្នាំ{animal} {sak}", f"ព.ស. {kh_num(ky + 544)}"


def lunar_info(when):
    """ចន្ទគតិប្រហាក់ប្រហែលពីអាយុព្រះចន្ទ៖ (ស្លាក, emoji, ឈ្មោះផាស, ថ្ងៃសីល?, អាយុព្រះចន្ទ)"""
    age = ((when - MOON_REF).total_seconds() / 86400) % SYNODIC_DAYS
    day = int(age) + 1
    if day <= 15:
        label = f"{kh_num(day)} កើត"
    else:
        label = f"{kh_num(day - 15)} រោច"
    sil = day in (8, 15, 23) or day >= 29
    idx = int(age / SYNODIC_DAYS * 8 + 0.5) % 8
    return label, MOON_EMOJI[idx], MOON_NAME[idx], sil, age


def lunar_at(d):
    return lunar_info(dt.datetime.combine(d, dt.time(12), TZ).astimezone(dt.timezone.utc))


def month_calendar_text(year, month, today):
    first = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    ndays = (nxt - first).days
    animal_sak, be = khmer_year_text(dt.date(year, month, 20))
    lines = [f"🗓 ប្រតិទិនខែ{KH_MONTHS[month - 1]} ឆ្នាំ{kh_num(year)}",
             f"{animal_sak} • {be}", "", "📿 = ថ្ងៃសីល   🎌 = ថ្ងៃឈប់សម្រាក   👉 = ថ្ងៃនេះ", ""]
    for i in range(ndays):
        d = first + dt.timedelta(days=i)
        label, emoji, _, sil, _ = lunar_at(d)
        h = holiday_on(d)
        tag = ("🎌 " + HOLIDAY_INFO[h["key"]][0]) if h else ""
        mark = "👉" if d == today else "▫️"
        extra = " 📿" if sil else ""
        line = f"{mark} {kh_num(d.day).rjust(2)} {KH_DAYS[d.weekday()]} {emoji} {label}{extra} {tag}".rstrip()
        lines.append(line)
    lines.append("")
    lines.append("⚠️ ចន្ទគតិគណនាតាមវដ្តព្រះចន្ទ អាចខុសពីប្រតិទិនផ្លូវការ ១ ថ្ងៃ")
    return "\n".join(lines)


async def calendar_cmd(u, c):
    usage = ("ប្រើ៖\n/calendar – ថ្ងៃនេះ\n/calendar ថ្ងៃ-ខែ-ឆ្នាំ – ថ្ងៃណាមួយ (ឧ. /calendar 15-04-2027)\n"
             "/calendar ខែ-ឆ្នាំ – ទាំងខែ (ឧ. /calendar 04-2027)")
    raw = args_text(c).replace("/", "-").replace(".", "-")
    today = dt.datetime.now(TZ).date()
    if raw:
        m = re.fullmatch(r"(\d{1,2})-(\d{4})", raw)
        if m:
            mo, yr = int(m.group(1)), int(m.group(2))
            if not (1 <= mo <= 12 and 1900 <= yr <= 2200):
                return await u.message.reply_text(usage)
            return await u.message.reply_text(fit(month_calendar_text(yr, mo, today)))
        try:
            d = dt.datetime.strptime(raw, "%d-%m-%Y").date()
        except ValueError:
            return await u.message.reply_text(usage)
        if not (1900 <= d.year <= 2200):
            return await u.message.reply_text(usage)
    else:
        d = today
    label, emoji, phase, sil, age = lunar_at(d)
    animal_sak, be = khmer_year_text(d)
    lines = ["🗓 ប្រតិទិនខ្មែរ", "━━━━━━━━━━━━", "📅 " + kh_date_text(d).split("\n")[0],
             f"{animal_sak}", f"🙏 {be}", "", f"{emoji} ចន្ទគតិ (ប្រហាក់ប្រហែល)៖ {label}",
             f"   {phase}"]
    if sil:
        lines.append("📿 ថ្ងៃនេះជាថ្ងៃសីល (ថ្ងៃព្រះ)")
    else:
        for k in range(1, 20):
            dd = d + dt.timedelta(days=k)
            if lunar_at(dd)[3]:
                lines.append(f"📿 ថ្ងៃសីលបន្ទាប់៖ {kh_num(dd.day)} {KH_MONTHS[dd.month - 1]} "
                             f"({KH_DAYS[dd.weekday()]}) នៅសល់ {kh_num(k)} ថ្ងៃ")
                break
    to_full = (SYNODIC_DAYS / 2 - age) % SYNODIC_DAYS
    fd = d + dt.timedelta(days=round(to_full))
    lines.append(f"🌕 ព្រះចន្ទពេញវង់បន្ទាប់៖ {kh_num(fd.day)} {KH_MONTHS[fd.month - 1]} "
                 f"({'ថ្ងៃនេះ' if round(to_full) == 0 else 'នៅសល់ ' + kh_num(round(to_full)) + ' ថ្ងៃ'})")
    lines.append("")
    doy = d.timetuple().tm_yday
    left_year = (dt.date(d.year, 12, 31) - d).days
    lines.append(f"📆 ថ្ងៃទី {kh_num(doy)} នៃឆ្នាំ • សប្តាហ៍ទី {kh_num(d.isocalendar()[1])} • "
                 f"នៅសល់ {kh_num(left_year)} ថ្ងៃដល់ចុងឆ្នាំ")
    h = holiday_on(d)
    if h:
        lines.append(f"🎌 ថ្ងៃនេះជាថ្ងៃឈប់សម្រាក៖ {HOLIDAY_INFO[h['key']][0]}")
    nh = upcoming_holiday(d)
    if nh:
        left = (nh["start"] - d).days
        lines.append(f"⏭ បុណ្យបន្ទាប់៖ {HOLIDAY_INFO[nh['key']][0]}")
        lines.append(f"   {hol_range_text(nh)} • នៅសល់ {kh_num(left)} ថ្ងៃ")
    if h and h["key"] == "kny":
        lines.append("🎊 កំពុងប្រារព្ធបុណ្យចូលឆ្នាំខ្មែរ!")
    else:
        nky = dt.date(d.year, 4, 14)
        if nky < d:
            nky = dt.date(d.year + 1, 4, 14)
        lines.append(f"🎊 នៅសល់ {kh_num((nky - d).days)} ថ្ងៃទៀតដល់បុណ្យចូលឆ្នាំខ្មែរ (១៤ មេសា)")
    lines.append("")
    lines.append("💡 មើលទាំងខែ៖ /calendar ខែ-ឆ្នាំ   មើលបុណ្យទាំងឆ្នាំ៖ /holiday")
    lines.append("⚠️ ចន្ទគតិ ថ្ងៃសីល និង ព.ស. គណនាប្រហាក់ប្រហែល អាចខុសពីប្រតិទិនផ្លូវការ ១ ថ្ងៃ")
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
HEALTH_NOTE = ("⚠️ ព័ត៌មានទូទៅប៉ុណ្ណោះ មិនជំនួសការពិគ្រោះវេជ្ជបណ្ឌិតទេ។ "
               "បើមានជំងឺ ផ្ទៃពោះ ឬឈឺចាប់ សូមសួរគ្រូពេទ្យមុនចាប់ផ្តើម")

EXERCISE_TIPS = [
    "🚶 ដើរលឿន ៣០ នាទី រាល់ថ្ងៃ ជួយបេះដូង និងសម្ពាធឈាម",
    "🧘 លាតសន្ធឹងសាច់ដុំ ៥–១០ នាទី មុន និងក្រោយការហាត់",
    "🏋️ ហាត់ទម្ងន់ខ្លួនឯង (ចុចដី ស្ក្វាត) ២–៣ ដងក្នុងមួយសប្តាហ៍",
    "🚴 ជិះកង់ ឬហែលទឹក ជាកីឡាស្រាលសម្រាប់សន្លាក់ជង្គង់",
    "😴 គេងឱ្យបាន ៧–៨ ម៉ោងក្នុងមួយយប់ ដើម្បីឱ្យសាច់ដុំងើបឡើងវិញ",
    "💧 ផឹកទឹកឱ្យគ្រប់គ្រាន់ ជាពិសេសមុន ពេល និងក្រោយហាត់",
    "📈 បង្កើនកម្រិតហាត់បន្តិចម្តងៗ កុំធ្វើច្រើនពេកភ្លាមៗ",
    "🤸 ហាត់ភាពបត់បែន (យូហ្គា លាតសន្ធឹង) ជាប្រចាំ",
    "🔥 ហាត់កម្តៅរាងកាយ ៥ នាទី មុនចាប់ផ្តើមហាត់ពិតប្រាកដ",
    "🧊 ធ្វើឱ្យរាងកាយត្រជាក់ដោយបន្ថយល្បឿនបន្តិចម្តងៗ ៣–៥ នាទី ក្រោយហាត់",
    "🪜 ឡើងជណ្តើរជំនួសជណ្តើរយន្ត ជាលំហាត់ប្រចាំថ្ងៃដ៏ងាយស្រួល",
    "📱 ក្រោកឈរ និងដើរ ៥ នាទី រាល់ម៉ោងបើអង្គុយធ្វើការយូរ",
    "👟 ពាក់ស្បែកជើងសមស្រប ដើម្បីការពារជង្គង់ និងកជើង",
    "🥤 កុំផឹកភេសជ្ជៈផ្អែមៗមុនហាត់ ផឹកទឹកសុទ្ធល្អជាង",
    "🍌 បរិភោគអាហារស្រាលដូចជាចេក មុនហាត់ ៣០–៦០ នាទី",
    "🍳 បរិភោគប្រូតេអ៊ីន (ស៊ុត ត្រី សណ្តែក) ក្រោយហាត់ ជួយឱ្យសាច់ដុំងើបឡើង",
    "⏱ លំហាត់ម្តងៗ ២០–៤០ នាទី ល្អគ្រប់គ្រាន់សម្រាប់អ្នកចាប់ផ្តើម",
    "📅 កំណត់ថ្ងៃសម្រាក ១–២ ថ្ងៃក្នុងមួយសប្តាហ៍ ដើម្បីឱ្យរាងកាយស្រួល",
    "🎯 កំណត់គោលដៅតូចៗ និងអាចធ្វើបាន ដូចជាដើរ ៦,០០០ ជំហានក្នុងមួយថ្ងៃ",
    "👥 ហាត់ជាមួយមិត្តភក្តិ ជួយឱ្យមានកម្លាំងចិត្ត និងប្រើពេលបានយូរ",
    "🧠 លំហាត់ជួយបន្ថយភាពតានតឹង និងជួយឱ្យចិត្តស្រស់ស្រាយ",
    "🏊 ហែលទឹក ជាលំហាត់ដែលប្រើសាច់ដុំទូទាំងខ្លួន ហើយមិនសង្កត់សន្លាក់",
    "🛑 បើឈឺទ្រូង វិលមុខ ឬពិបាកដកដង្ហើម សូមឈប់ភ្លាម ហើយទៅពេទ្យ",
    "☀️ ហាត់ពេលព្រឹកព្រលឹម ឬល្ងាចនៅពេលក្តៅតិច ដើម្បីជៀសវាងក្តៅខ្លាំងពេក",
]

EXERCISE_GUIDES = {
    "ចាប់ផ្តើម": ("🌱 ចាប់ផ្តើមហាត់ប្រាណសម្រាប់អ្នកថ្មី", [
        "សប្តាហ៍ទី ១–២៖ ដើរលឿន ២០ នាទី ៣ ដង/សប្តាហ៍",
        "សប្តាហ៍ទី ៣–៤៖ ដើរ ៣០ នាទី ៤ ដង + លាតសន្ធឹង ៥ នាទី",
        "សប្តាហ៍ទី ៥–៦៖ បន្ថែមហាត់ទម្ងន់ខ្លួន ២ ដង (ចុចដីជាប់ជញ្ជាំង ស្ក្វាតលើកៅអី)",
        "សប្តាហ៍ទី ៧–៨៖ ដើរ/ជិះកង់ ៤០ នាទី ៤ ដង + ហាត់សាច់ដុំ ២ ដង",
        "ក្បួនសំខាន់៖ អាចនិយាយបានពេលហាត់ តែមិនអាចច្រៀងបាន",
        "បើអស់កម្លាំងខ្លាំង ឬឈឺសន្លាក់ សូមបន្ថយ ហើយសម្រាក ១ ថ្ងៃ"]),
    "ផ្ទះ": ("🏠 ហាត់នៅផ្ទះ (មិនត្រូវការឧបករណ៍)", [
        "ស្ក្វាត (អង្គុយក្រោកឈរ) ៣ ឈុត × ១២ ដង",
        "ចុចដី ៣ ឈុត × ៨–១២ ដង (ដំបូងអាចចុចលើជង្គង់)",
        "ឡង់ (ជំហានទៅមុខ) ៣ ឈុត × ១០ ដង/ជើង",
        "ផ្លាង់ (ទប់ខ្លួនឱ្យត្រង់) ៣ ដង × ២០–៤៥ វិនាទី",
        "ស្ពានគូទ (ដេកហើយលើកត្រគាក) ៣ ឈុត × ១៥ ដង",
        "ដើរនៅនឹងកន្លែង ៣ នាទី ចន្លោះឈុត",
        "សម្រាក ៣០–៦០ វិនាទី រវាងឈុត ហើយធ្វើឱ្យបានសរុប ២០–៣០ នាទី"]),
    "បេះដូង": ("❤️ លំហាត់បេះដូង (កាឌីយ៉ូ)", [
        "ដើរលឿន ៣០ នាទី ៥ ថ្ងៃ/សប្តាហ៍ (សមស្របបំផុតសម្រាប់មនុស្សភាគច្រើន)",
        "រត់ស្រាល ២០ នាទី ៣ ដង/សប្តាហ៍",
        "ជិះកង់ ៣០–៤៥ នាទី ស្រាលចំពោះសន្លាក់",
        "ហែលទឹក ២០–៣០ នាទី ប្រើសាច់ដុំទូទាំងខ្លួន",
        "លោតខ្សែពួរ ១០ នាទី ក្តៅលឿន ប៉ុន្តែប្រុងប្រយ័ត្នជង្គង់",
        "គោលដៅ៖ យ៉ាងតិច ១៥០ នាទី/សប្តាហ៍ (កម្រិតមធ្យម) តាមអនុសាសន៍អង្គការសុខភាពពិភពលោក"]),
    "សាច់ដុំ": ("💪 លំហាត់ទម្ងន់ និងសាច់ដុំ", [
        "ហាត់សាច់ដុំគ្រប់ក្រុម ២–៣ ថ្ងៃ/សប្តាហ៍ (មិនហាត់ក្រុមតែមួយតគ្នាទេ)",
        "ជ្រើសចលនាធំ៖ ស្ក្វាត ចុចដី ទាញខ្នង (ជាមួយខ្សែកៅស៊ូ) សង្កត់ស្មា",
        "៣ ឈុត × ៨–១២ ដង ជាមួយទម្ងន់ដែលធ្វើបានលំបាកនៅដងចុងក្រោយ",
        "សម្រាក ១–២ នាទី រវាងឈុត និង ៤៨ ម៉ោង មុនហាត់ក្រុមដដែល",
        "កម្រិតប្រូតេអ៊ីនគ្រប់គ្រាន់ និងគេង ៧–៨ ម៉ោង ជួយឱ្យសាច់ដុំលូតលាស់",
        "ទម្រង់ត្រឹមត្រូវសំខាន់ជាងទម្ងន់ធ្ងន់ ដើម្បីជៀសវាងរបួស"]),
    "លាតសន្ធឹង": ("🧘 លាតសន្ធឹង និងភាពបត់បែន", [
        "កញ្ចឹងក ៖ ងាកក្បាលទៅឆ្វេង/ស្តាំ ១៥ វិនាទី/ម្ខាង",
        "ស្មា ៖ ទាញដៃឆ្លងទ្រូង ២០ វិនាទី/ម្ខាង",
        "ខ្នងលើ ៖ ចាប់ដៃទាំងពីរពីមុខ ហើយបត់ខ្នងមកក្រោយ ២០ វិនាទី",
        "ខ្នងក្រោម ៖ ដេកផ្ងារ ទាញជង្គង់មកទ្រូង ២០ វិនាទី/ជើង",
        "ភ្លៅក្រោយ ៖ អង្គុយលាតជើងទៅមុខ យកដៃទៅជើង ២០ វិនាទី",
        "ភ្លៅមុខ ៖ ឈរចាប់កជើងទាញទៅគូទ ២០ វិនាទី/ជើង",
        "ដកដង្ហើមយឺតៗ កុំបត់ខ្លាំងរហូតឈឺ និងកុំលោតស្ទុះពេលលាត"]),
    "ការិយាល័យ": ("💼 ហាត់នៅកន្លែងធ្វើការ", [
        "រៀងរាល់ ៥០ នាទី ក្រោកឈរ និងដើរ ២–៣ នាទី",
        "បង្វិលស្មាមកក្រោយ ១០ ដង ជួយសាច់ដុំស្មា និងកដែលតឹង",
        "លាតកដៃ និងកដៃ ៣០ វិនាទី ពេលវាយអក្សរយូរ",
        "ក្បួន ២០-២០-២០៖ រៀងរាល់ ២០ នាទី មើលចម្ងាយ ២០ ហ្វីត រយៈពេល ២០ វិនាទី ការពារភ្នែក",
        "អង្គុយត្រង់ ជើងដាក់លើដី អេក្រង់នៅកម្រិតភ្នែក",
        "ស្ក្វាតលើកៅអី ១០ ដង ២–៣ ដងក្នុងមួយថ្ងៃ",
        "ឡើងជណ្តើរជំនួសជណ្តើរយន្ត និងដើរពេលទូរស័ព្ទ"]),
    "ផែនការ": ("📅 ផែនការហាត់ ១ សប្តាហ៍ (ឧទាហរណ៍)", [
        "ចន្ទ ៖ ដើរលឿន ៣០ នាទី + លាតសន្ធឹង ៥ នាទី",
        "អង្គារ ៖ ហាត់សាច់ដុំទាំងខ្លួន ២៥ នាទី (ស្ក្វាត ចុចដី ផ្លាង់)",
        "ពុធ ៖ សម្រាកសកម្ម (ដើរលេង ឬលាតសន្ធឹង)",
        "ព្រហស្បតិ៍ ៖ ជិះកង់ ឬរត់ស្រាល ៣០ នាទី",
        "សុក្រ ៖ ហាត់សាច់ដុំទាំងខ្លួន ២៥ នាទី",
        "សៅរ៍ ៖ ហែលទឹក ឬលេងកីឡា ៤៥ នាទី",
        "អាទិត្យ ៖ សម្រាក ឬដើរស្រាលៗ + លាតសន្ធឹង"]),
}
EXERCISE_ALIASES = {"កាឌីយ៉ូ": "បេះដូង", "ទម្ងន់": "សាច់ដុំ", "ថ្ងៃ": "ផែនការ", "សប្តាហ៍": "ផែនការ",
                    "អ្នកថ្មី": "ចាប់ផ្តើម", "ធ្វើការ": "ការិយាល័យ", "ពត់": "លាតសន្ធឹង", "គេហដ្ឋាន": "ផ្ទះ"}

DIET_TIPS = [
    "🥬 បរិភោគបន្លែ និងផ្លែឈើជាច្រើនប្រភេទ យ៉ាងតិច ៥ ចំណែក/ថ្ងៃ",
    "🐟 ជ្រើសប្រូតេអ៊ីនពីត្រី ស៊ុត សណ្តែក និងសាច់មាន់ ជាជាងសាច់ក្រហមច្រើន",
    "🍚 ជ្រើសអង្ករកំហាប់ (អង្ករក្រហម) ឬធញ្ញជាតិពេញ ជំនួសអង្ករសធ្លាយតែមួយមុខ",
    "🥛 ជ្រើសទឹកដោះគោគ្មានស្ករ និងក្នុងកម្រិតសមរម្យ",
    "🧂 កាត់បន្ថយអំបិល ទឹកត្រី ម្សៅរសជាតិ (ប៊ីចេង) និងអាហារកែច្នៃ",
    "🍬 កាត់បន្ថយស្ករ ភេសជ្ជៈផ្អែម និងនំផ្អែម",
    "🍳 កាត់បន្ថយអាហារចៀន អាំងក្តៅខ្លាំង ជ្រើសស្ងោរ ចំហុយ ឬអាំងស្រាល",
    "🥣 បរិភោគឱ្យទៀងទាត់ ៣ ពេល កុំអត់អាហារយូរ",
    "💧 ផឹកទឹកសុទ្ធជាប្រចាំ ជាជាងភេសជ្ជៈផ្អែម",
    "🍽 ចានល្អ ៖ ពាក់កណ្តាលបន្លែ មួយភាគបួនប្រូតេអ៊ីន មួយភាគបួនបាយ",
    "🥜 គ្រាប់ធញ្ញជាតិ (ដូចជាសណ្តែកដី) ក្នុងកម្រិតតូច ជាអាហារសម្រន់ល្អ",
    "🍊 ផ្លែឈើស្រស់ល្អជាងទឹកផ្លែឈើដាក់ស្ករ ព្រោះមានសរសៃអាហារ",
    "⏰ បរិភោគយឺតៗ ទំពារឱ្យល្អ ជួយឱ្យដឹងថាឆ្អែតទាន់ពេល",
    "🌙 កុំបរិភោគច្រើនក្នុងរយៈ ២–៣ ម៉ោង មុនចូលគេង",
    "🛒 អានស្លាកអាហារ ហើយជ្រើសអាហារដែលមានស្ករ និងអំបិលតិច",
    "🍲 ម្ហូបខ្មែរជាច្រើនដូចជាសម្លម្ជូរ សម្លកកូរ មានបន្លែច្រើន ល្អសម្រាប់សុខភាព បើមិនប្រើខ្លាញ់ និងអំបិលច្រើនពេក",
    "🧑‍🍳 ចម្អិនអាហារដោយខ្លួនឯង ជួយគ្រប់គ្រងស្ករ អំបិល និងខ្លាញ់",
    "🥚 ស៊ុតមួយ ឬពីរគ្រាប់ក្នុងមួយថ្ងៃ ជាប្រភពប្រូតេអ៊ីនល្អសម្រាប់មនុស្សភាគច្រើន",
    "🦐 អាហារសមុទ្រ និងត្រីទឹកសាបមានប្រូតេអ៊ីន ហើយខ្លាញ់តិចជាងសាច់ក្រហម",
    "☕ កាហ្វេក្នុងកម្រិតសមរម្យ ហើយកុំដាក់ស្ករ ឬទឹកដោះគោខាប់ច្រើន",
]
HEALTHY_KH_FOODS = [
    "ត្រីអាំង ឬត្រីចំហុយ ជាមួយបន្លែ",
    "សម្លម្ជូរគ្រឿង សម្លម្ជូរយៀន (ដាក់ខ្លាញ់តិច)",
    "បន្លែលាយ ឆាតិចខ្លាញ់ ឬបន្លែស្ងោរ",
    "អាម៉ុកត្រី (បរិភោគក្នុងកម្រិត) ព្រោះមានខ្លាញ់ប្រេងដូង",
    "សម្លស្ងោរបន្លែ និងត្រីស្ងោរ",
    "បបរត្រី ឬបបរសាច់មាន់ ស្រាលសម្រាប់ព្រឹក",
    "សាឡាត់ត្រកួន ឬសាឡាត់បន្លែ ដាក់ទឹកក្រូចឆ្មារ",
    "ដំឡូងជ្វា ដំឡូងមី ស្ងោរ ជាអាហារសម្រន់",
    "ផ្លែឈើក្នុងស្រុក ដូចជា ស្វាយ ចេក ល្ហុង ឪឡឹក",
]
KH_FOOD_KCAL = [
    ("🍚 បាយសមួយចាន (~២០០ ក្រាម)", "៣០០–៣៥០"),
    ("🥣 បបរសាច់មួយចាន", "២០០–៣០០"),
    ("🍜 នំបញ្ចុកសម្លខ្មែរមួយចាន", "៣៥០–៤៥០"),
    ("🍜 គុយទាវមួយចាន", "៤០០–៥០០"),
    ("🍛 បាយឆាមួយចាន", "៤៥០–៦០០"),
    ("🥩 បាយសាច់ជ្រូកអាំងមួយចាន", "៥០០–៦០០"),
    ("🥘 ឡុកឡាក់សាច់គោ + បាយ", "៥៥០–៧០០"),
    ("🐟 អាម៉ុកត្រីមួយចំណែក", "២៥០–៣៥០"),
    ("🍲 សម្លម្ជូរគ្រឿងមួយចាន (មិនរួមបាយ)", "១៥០–២៥០"),
    ("🍲 សម្លកកូរមួយចាន (មិនរួមបាយ)", "២៥០–៣៥០"),
    ("🐟 ត្រីអាំងមួយចំណិតតូច", "១៥០–២០០"),
    ("🍌 ចេកមួយផ្លែ", "~១០០"),
    ("🥭 ស្វាយមួយផ្លែតូច", "~១៥០"),
    ("🍉 ឪឡឹកមួយចំណិត", "~៥០"),
    ("☕ កាហ្វេទឹកដោះគោដាក់ស្ករមួយកែវ", "១៥០–២៥០"),
    ("🥤 ភេសជ្ជៈផ្អែម ១ កំប៉ុង", "~១៤០"),
]
DIET_GUIDES = {
    "បន្ថយទម្ងន់": ("⚖️ របបអាហារសម្រាប់បន្ថយទម្ងន់ប្រកបដោយសុវត្ថិភាព", [
        "បន្ថយមិនលើស ០.៤៥–០.៨ គ.ក/សប្តាហ៍ គឺជាល្បឿនសុវត្ថិភាព",
        "កាត់បន្ថយកាឡូរីបន្តិចបន្ទួច (ប្រហែល ១៥–២០% នៃកម្រិតប្រើប្រាស់) កុំអត់អាហារ",
        "បរិភោគប្រូតេអ៊ីនគ្រប់ពេល (ត្រី ស៊ុត សណ្តែក) ដើម្បីឆ្អែតយូរ",
        "បន្លែ និងសរសៃអាហារពេញពាក់កណ្តាលចាន",
        "កាត់ភេសជ្ជៈផ្អែម នំផ្អែម និងអាហារចៀន",
        "ហាត់ប្រាណ និងគេង ៧–៨ ម៉ោង ជួយគ្រប់គ្រងសម្រេចចិត្តបរិភោគ",
        "ប្រើ /bmr ដើម្បីដឹងកាឡូរីប្រើប្រាស់ ហើយកុំទទួលទានតិចជាង BMR",
        "មិនសមស្របសម្រាប់កុមារ ស្ត្រីមានផ្ទៃពោះ ឬអ្នកមានជំងឺ សូមពិគ្រោះវេជ្ជបណ្ឌិត"]),
    "ឡើងទម្ងន់": ("💪 របបអាហារសម្រាប់ឡើងទម្ងន់ និងសាច់ដុំ", [
        "បន្ថែមកាឡូរី ១០–១៥% លើកម្រិតប្រើប្រាស់ (ប្រើ /bmr ដើម្បីដឹង)",
        "ប្រូតេអ៊ីន ១.២–១.៦ ក្រាម/គ.ក ក្នុងមួយថ្ងៃ ជាមួយលំហាត់ទម្ងន់",
        "បរិភោគ ៤–៥ ដងក្នុងមួយថ្ងៃ មានអាហារសម្រន់ត្រឹមត្រូវ",
        "ជ្រើសខ្លាញ់ល្អ ដូចជាត្រី សណ្តែកដី ទឹកដោះគោ ស៊ុត",
        "បន្ថែមបាយ ដំឡូង ឬនំបុ័ង ជាប្រភពថាមពល",
        "កុំពឹងលើអាហារកែច្នៃ ឬផ្អែមច្រើនដើម្បីបង្កើនទម្ងន់",
        "គេង ៧–៨ ម៉ោង និងហាត់ទម្ងន់ ២–៣ ដង/សប្តាហ៍"]),
    "ម្ហូបខ្មែរ": ("🍲 កាឡូរីម្ហូបខ្មែរ (ប្រហាក់ប្រហែល)", [f"{n}៖ {k} កាឡូរី" for n, k in KH_FOOD_KCAL]
                   + ["", "ចំនួនកាឡូរីប្រែប្រួលតាមបរិមាណ និងរបៀបចម្អិន"]),
    "ព្រឹក": ("🌅 អាហារពេលព្រឹកល្អៗ", [
        "បបរត្រី ឬបបរសាច់ជ្រូក បន្ថែមបន្លែបៃតង",
        "ស៊ុតចៀន ឬស៊ុតស្ងោរ ២ គ្រាប់ ជាមួយនំបុ័ង និងបន្លែ",
        "នំបញ្ចុកសម្លខ្មែរ ដាក់បន្លែច្រើន",
        "ចេក ១ ផ្លែ + ទឹកដោះគោគ្មានស្ករ",
        "បាយក្តៅជាមួយត្រីអាំង និងបន្លែ",
        "ធញ្ញជាតិពេញ (ដូចជាអូតមីល) ជាមួយទឹកដោះគោ និងផ្លែឈើ",
        "ជៀសវាងនំផ្អែម និងកាហ្វេដាក់ស្ករច្រើនពេលព្រឹក"]),
    "សម្រន់": ("🍎 អាហារសម្រន់សុខភាព", [
        "ផ្លែឈើស្រស់ (ចេក ស្វាយ ក្រូច ឪឡឹក)",
        "សណ្តែកដីឆ្អិន ឬសណ្តែកបួនមួយក្តាប់តូច",
        "ស៊ុតស្ងោរ ១ គ្រាប់",
        "ដំឡូងជ្វាស្ងោរ ឬដំឡូងមីស្ងោរ",
        "ទឹកដោះគោគ្មានស្ករ ឬយ៉ាអួ",
        "បន្លែស្រស់ ត្រសក់ ការ៉ុត",
        "ជៀសវាងនំចំណិតចៀន និងអាហារកែច្នៃ"]),
    "ទឹក": ("💧 ការផឹកទឹក", [
        "មនុស្សធំភាគច្រើនត្រូវការ ១.៥–២.៥ លីត្រ/ថ្ងៃ (ប្រែប្រួលតាមអាកាស និងសកម្មភាព)",
        "ពណ៌ទឹកនោមលឿងស្រាល ជាសញ្ញាថាផឹកគ្រប់គ្រាន់",
        "ផឹកបន្ថែមពេលក្តៅ ហាត់ប្រាណ ឬឈឺគ្រុន",
        "ផឹកមួយកែវពេលក្រោកពីគេង និងមុនបរិភោគ",
        "កាត់បន្ថយភេសជ្ជៈផ្អែម និងអាល់កុល",
        "អ្នកមានជំងឺតម្រងនោម ឬបេះដូង ត្រូវសួរគ្រូពេទ្យអំពីបរិមាណទឹក"]),
    "ចៀសវាង": ("🚫 អាហារ និងទម្លាប់គួរកាត់បន្ថយ", [
        "ភេសជ្ជៈផ្អែម និងទឹកកាបូនិច",
        "អាហារចៀនប្រេងច្រើន និងអាហារបន្ទាន់",
        "សាច់កែច្នៃ និងសាច់ប្រៃ",
        "អំបិល ទឹកត្រី ម្សៅរសជាតិ (ប៊ីចេង) ច្រើនក្នុងមួយពេល",
        "ស្រា និងបារី",
        "បរិភោគភ្លាមមុនចូលគេង និងអត់អាហារជាញឹកញាប់",
        "អាហារដែលមិនស្អាត ឬទុកយូរ ជាហេតុនាំឱ្យរាករូស"]),
    "ផែនការ": ("📋 ឧទាហរណ៍ម៉ឺនុយ ១ ថ្ងៃ", [
        "🌅 ព្រឹក ៖ បបរត្រី + បន្លែ + ចេក ១ ផ្លែ",
        "🍎 សម្រន់ ៖ ផ្លែឈើ ឬសណ្តែកដីមួយក្តាប់",
        "☀️ ថ្ងៃត្រង់ ៖ បាយ ១ ចាន + សម្លម្ជូរគ្រឿងត្រី + បន្លែស្ងោរ",
        "🥜 សម្រន់ ៖ យ៉ាអួ ឬស៊ុតស្ងោរ ១ គ្រាប់",
        "🌙 ល្ងាច ៖ បាយតូច + ត្រីអាំង + សាឡាត់បន្លែ + ស៊ុប",
        "💧 ផឹកទឹក ៦–៨ កែវ ពេញមួយថ្ងៃ",
        "បរិភោគអាហារពេលល្ងាចឱ្យមុនចូលគេង ២–៣ ម៉ោង"]),
}
DIET_ALIASES = {"ស្គម": "ឡើងទម្ងន់", "សាច់ដុំ": "ឡើងទម្ងន់", "ធាត់": "បន្ថយទម្ងន់", "ស្រក": "បន្ថយទម្ងន់",
                "ខ្មែរ": "ម្ហូបខ្មែរ", "កាឡូរី": "ម្ហូបខ្មែរ", "អាហារពេលព្រឹក": "ព្រឹក", "ម៉ឺនុយ": "ផែនការ",
                "ញ៉ាំ": "ផែនការ", "ផឹក": "ទឹក"}
HEALTH_FACTS = [
    "💤 ការគេងមិនគ្រប់ ធ្វើឱ្យងាយធាត់ ងាយអស់កម្លាំង និងសម្រេចចិត្តមិនសូវល្អ",
    "🧼 លាងដៃដោយសាប៊ូ ២០ វិនាទី ជួយការពារជំងឺរាករូស និងផ្តាសាយ",
    "🦟 កម្ចាត់កន្លែងទឹកដាក់នឹង (អាង ទុយោ ក្រុង) ដើម្បីការពារគ្រុនឈាម",
    "☀️ ជៀសវាងកម្តៅថ្ងៃខ្លាំងម៉ោង ១០–១៦ ហើយផឹកទឹកឱ្យគ្រប់",
    "🚭 ការឈប់ជក់បារី ជួយបេះដូង សួត និងបន្ថយហានិភ័យមហារីក",
    "🩺 ពិនិត្យសុខភាពជាប្រចាំ (សម្ពាធឈាម ស្ករក្នុងឈាម) រៀងរាល់ឆ្នាំ",
    "👀 សម្រាកភ្នែករៀងរាល់ ២០ នាទី នៅពេលមើលអេក្រង់",
    "🧠 ភាពតានតឹងយូរៗ ប៉ះពាល់សុខភាព សូមសម្រាក និងនិយាយជាមួយអ្នកទុកចិត្ត",
    "🦷 ដុសធ្មេញ ២ ដងក្នុងមួយថ្ងៃ និងពិនិត្យធ្មេញ ១–២ ដងក្នុងមួយឆ្នាំ",
    "💉 ចាក់វ៉ាក់សាំងតាមកាលកំណត់ ជួយការពារជំងឺធ្ងន់ធ្ងរ",
    "🍚 ការបរិភោគយឺតៗ ជួយឱ្យដឹងថាឆ្អែតទាន់ពេល",
    "🪑 អង្គុយយូរពេក ប៉ះពាល់ខ្នង និងបេះដូង ចូរក្រោកដើររៀងរាល់ម៉ោង",
    "🤒 ពេលគ្រុនក្តៅ ត្រូវសម្រាក ផឹកទឹក ហើយទៅពេទ្យបើគ្រុនខ្លាំង ឬមានរោគសញ្ញាធ្ងន់",
    "🍬 ស្ករលើស បង្កើនហានិភ័យជំងឺទឹកនោមផ្អែម និងធាត់",
    "🧂 អំបិលលើស បង្កើនសម្ពាធឈាម ដែលជាហានិភ័យនៃជំងឺបេះដូង",
    "🏃 ហាត់ប្រាណជួយឱ្យចិត្តស្រស់ស្រាយ និងគេងលក់ស្រួលជាងមុន",
    "🤝 ទំនាក់ទំនងល្អជាមួយមិត្តភក្តិ និងគ្រួសារ ជួយសុខភាពផ្លូវចិត្តយ៉ាងសំខាន់",
    "🥗 បន្លែ និងផ្លែឈើជាច្រើនពណ៌ ផ្តល់វីតាមីន និងសរសៃអាហារចម្រុះ",
]


def pick_alias(arg, table, aliases):
    arg = arg.strip()
    if arg in table:
        return arg
    return aliases.get(arg)


async def health_menu(u, c):
    fact = random.choice(HEALTH_FACTS)
    await u.message.reply_text(
        "🩺 ការថែទាំសុខភាព\n\n"
        "🏃 /exercise – គន្លឹះលំហាត់ប្រាណ\n"
        "   ប្រភេទ៖ ចាប់ផ្តើម • ផ្ទះ • បេះដូង • សាច់ដុំ • លាតសន្ធឹង • ការិយាល័យ • ផែនការ\n"
        "   ឧ. /exercise ផ្ទះ\n\n"
        "🥗 /diet – គន្លឹះរបបអាហារ\n"
        "   ប្រភេទ៖ បន្ថយទម្ងន់ • ឡើងទម្ងន់ • ម្ហូបខ្មែរ • ព្រឹក • សម្រន់ • ទឹក • ចៀសវាង • ផែនការ\n"
        "   ឧ. /diet ម្ហូបខ្មែរ\n\n"
        "🔥 /bmr ភេទ អាយុ កម្ពស់(ស.ម) ទម្ងន់(គ.ក) [កម្រិតសកម្មភាព ១–៥]\n"
        "   គណនា BMI ទម្ងន់ល្អ BMR កាឡូរីប្រើប្រាស់ ទឹក និងប្រូតេអ៊ីន\n"
        "   ឧ. /bmr ប្រុស 25 170 65 3\n\n"
        f"💡 គន្លឹះថ្ងៃនេះ៖ {fact}\n\n" + HEALTH_NOTE)


async def exercise(u, c):
    arg = args_text(c)
    if arg:
        key = pick_alias(arg, EXERCISE_GUIDES, EXERCISE_ALIASES)
        if key:
            title, items = EXERCISE_GUIDES[key]
            return await u.message.reply_text(
                fit(title + "\n\n" + "\n".join(f"• {x}" for x in items) + "\n\n" + HEALTH_NOTE))
        return await u.message.reply_text(
            "រកមិនឃើញប្រភេទនេះទេ 🤔\nប្រភេទមាន៖ " + " • ".join(EXERCISE_GUIDES) + "\nឧ. /exercise ផ្ទះ")
    tips = random.sample(EXERCISE_TIPS, 5)
    await u.message.reply_text(
        "🏃 គន្លឹះលំហាត់ប្រាណ\n\n" + "\n".join(tips)
        + "\n\n📚 មើលជាក្រុម៖ /exercise ប្រភេទ\nប្រភេទ៖ " + " • ".join(EXERCISE_GUIDES)
        + "\n\n" + HEALTH_NOTE)


async def diet(u, c):
    arg = args_text(c)
    if arg:
        key = pick_alias(arg, DIET_GUIDES, DIET_ALIASES)
        if key:
            title, items = DIET_GUIDES[key]
            body = "\n".join(x if x == "" or x.startswith(("🍚", "🥣", "🍜", "🍛", "🥩", "🥘", "🐟", "🍲", "🍌", "🥭", "🍉", "☕", "🥤",
                                                             "🌅", "🍎", "☀️", "🥜", "🌙", "💧")) else f"• {x}"
                             for x in items)
            return await u.message.reply_text(fit(title + "\n\n" + body + "\n\n" + HEALTH_NOTE))
        return await u.message.reply_text(
            "រកមិនឃើញប្រភេទនេះទេ 🤔\nប្រភេទមាន៖ " + " • ".join(DIET_GUIDES) + "\nឧ. /diet ម្ហូបខ្មែរ")
    tips = random.sample(DIET_TIPS, 6)
    foods = random.sample(HEALTHY_KH_FOODS, 4)
    await u.message.reply_text(
        fit("🥗 គន្លឹះរបបអាហារ\n\n" + "\n".join(tips)
            + "\n\n🍲 ម្ហូបសុខភាពខ្មែរ៖\n" + "\n".join(f"• {x}" for x in foods)
            + "\n\n📚 មើលជាក្រុម៖ /diet ប្រភេទ\nប្រភេទ៖ " + " • ".join(DIET_GUIDES)
            + "\n\n" + HEALTH_NOTE))


ACTIVITY_LEVELS = [(1.2, "អង្គុយច្រើន ស្ទើរតែមិនហាត់"), (1.375, "ហាត់ស្រាល ១–៣ ដង/សប្តាហ៍"),
                   (1.55, "ហាត់មធ្យម ៣–៥ ដង/សប្តាហ៍"), (1.725, "ហាត់ខ្លាំង ៦–៧ ដង/សប្តាហ៍"),
                   (1.9, "ហាត់ខ្លាំងបំផុត ឬការងារធ្ងន់")]


def bmi_class(b):
    """ចំណាត់ថ្នាក់ BMI តាមស្តង់ដារអង្គការសុខភាពពិភពលោកសម្រាប់អាស៊ី"""
    if b < 18.5:
        return "ស្គមពេក ⚠️"
    if b < 23:
        return "ធម្មតា ✅"
    if b < 25:
        return "លើសទម្ងន់បន្តិច 🟡"
    if b < 30:
        return "ធាត់ កម្រិតទី ១ 🟠"
    return "ធាត់ កម្រិតទី ២ 🔴"


async def bmr(u, c):
    usage = ("ប្រើ៖ /bmr ភេទ អាយុ កម្ពស់(ស.ម) ទម្ងន់(គ.ក) [កម្រិតសកម្មភាព ១–៥]\n"
             "ឧ. /bmr ប្រុស 25 170 65\nឧ. /bmr ស្រី 30 158 52 3\n\n"
             "កម្រិតសកម្មភាព៖\n" + "\n".join(f"{i + 1} = {t}" for i, (_, t) in enumerate(ACTIVITY_LEVELS)))
    if u.effective_chat.type != "private":
        return await u.message.reply_text(
            "🔒 សូមប្រើ /bmr ក្នុងការជជែកផ្ទាល់ជាមួយខ្ញុំ (private) ដើម្បីការពារព័ត៌មានផ្ទាល់ខ្លួន")
    if len(c.args) not in (4, 5):
        return await u.message.reply_text(usage)
    sex, age, h, w = c.args[0].lower(), c.args[1], c.args[2], c.args[3]
    if sex in ("ប្រុស", "m", "male"):
        male = True
    elif sex in ("ស្រី", "f", "female"):
        male = False
    else:
        return await u.message.reply_text("ភេទត្រូវជា ប្រុស ឬ ស្រី\n\n" + usage)
    try:
        age, h, w = int(age), float(h), float(w)
    except ValueError:
        return await u.message.reply_text("អាយុ កម្ពស់ និងទម្ងន់ត្រូវជាលេខ\n\n" + usage)
    level = None
    if len(c.args) == 5:
        try:
            level = int(c.args[4])
        except ValueError:
            level = 0
        if not (1 <= level <= 5):
            return await u.message.reply_text("កម្រិតសកម្មភាពត្រូវជាលេខ ១ ដល់ ៥\n\n" + usage)
    if not (10 <= age <= 100 and 100 <= h <= 250 and 30 <= w <= 300):
        return await u.message.reply_text(
            "តម្លៃមិនស្ថិតក្នុងជួរសមស្រប (អាយុ 10–100, កម្ពស់ 100–250, ទម្ងន់ 30–300)\n\n" + usage)
    base = 10 * w + 6.25 * h - 5 * age + (5 if male else -161)
    hm = h / 100
    bmi = w / (hm * hm)
    lines = ["🔥 លទ្ធផលសុខភាពរបស់អ្នក", "━━━━━━━━━━━━",
             f"👤 {'ប្រុស' if male else 'ស្រី'} • {age} ឆ្នាំ • {h:g} ស.ម • {w:g} គ.ក", ""]
    if age >= 18:
        lo, hi = 18.5 * hm * hm, 22.9 * hm * hm
        lines += [f"📏 សន្ទស្សន៍ម៉ាសរាងកាយ (BMI)៖ {bmi:.1f} → {bmi_class(bmi)}",
                  f"🎯 ទម្ងន់ល្អសម្រាប់កម្ពស់នេះ៖ {lo:.1f} – {hi:.1f} គ.ក", ""]
    else:
        lines += [f"📏 BMI៖ {bmi:.1f}",
                  "ℹ️ សម្រាប់អាយុក្រោម ១៨ ឆ្នាំ ត្រូវប្រៀបធៀបតាមតារាងកំណើនតាមអាយុ សូមពិគ្រោះគ្រូពេទ្យ", ""]
    lines.append(f"🔥 BMR (កាឡូរីដែលរាងកាយប្រើពេលសម្រាក)៖ ~{base:,.0f} កាឡូរី/ថ្ងៃ")
    lines.append("")
    lines.append("⚡ កាឡូរីប្រើប្រាស់សរុបក្នុងមួយថ្ងៃ តាមកម្រិតសកម្មភាព៖")
    for i, (f, t) in enumerate(ACTIVITY_LEVELS):
        mark = "👉" if level == i + 1 else "▫️"
        lines.append(f"{mark} {i + 1}. {t}៖ ~{base * f:,.0f}")
    if level and age >= 18:
        tdee = base * ACTIVITY_LEVELS[level - 1][0]
        lose = max(tdee * 0.85, base)
        gain = tdee * 1.10
        lines += ["", f"🎯 គោលដៅតាមកម្រិត {level}៖",
                  f"• រក្សាទម្ងន់៖ ~{tdee:,.0f} កាឡូរី",
                  f"• បន្ថយទម្ងន់បន្តិចម្តងៗ៖ ~{lose:,.0f} កាឡូរី (មិនទាបជាង BMR)",
                  f"• ឡើងទម្ងន់ និងសាច់ដុំ៖ ~{gain:,.0f} កាឡូរី"]
    elif level:
        lines += ["", "ℹ️ គោលដៅកាឡូរីសម្រាប់បន្ថយ/ឡើងទម្ងន់ ផ្តល់តែចំពោះអាយុ ១៨ ឆ្នាំឡើង។ សូមពិគ្រោះគ្រូពេទ្យ"]
    else:
        lines += ["", "💡 ដាក់លេខកម្រិតសកម្មភាព ១–៥ ដើម្បីទទួលគោលដៅកាឡូរី ឧ. /bmr ប្រុស 25 170 65 3"]
    wl, wh = w * 0.03, w * 0.035
    lines += ["", f"💧 ទឹកគួរផឹក៖ ~{wl:.1f}–{wh:.1f} លីត្រ/ថ្ងៃ (ប្រែប្រួលតាមអាកាស និងសកម្មភាព)",
              f"🥩 ប្រូតេអ៊ីនគួរបរិភោគ៖ ~{w * 0.8:.0f}–{w * 1.2:.0f} ក្រាម/ថ្ងៃ"
              "  (អ្នកហាត់ទម្ងន់អាចដល់ ១.៦ ក្រាម/គ.ក)",
              "", "📐 BMR គណនាតាមរូបមន្ត Mifflin-St Jeor ជាតម្លៃប៉ាន់ស្មាន", HEALTH_NOTE]
    await u.message.reply_text("\n".join(lines))


# (ពាក្យគន្លឹះក្នុងចំណងជើង, ការពន្យល់) - ជួរជាក់លាក់ជាងត្រូវនៅមុន
FOREX_GLOSSARY = [
    (("cpi", "consumer price"), "CPI = សន្ទស្សន៍តម្លៃអ្នកប្រើប្រាស់ វាស់ការឡើងថ្លៃទំនិញ (អតិផរណា)"),
    (("ppi", "producer price"), "PPI = សន្ទស្សន៍តម្លៃអ្នកផលិត វាស់ការឡើងថ្លៃនៅកម្រិតរោងចក្រ"),
    (("pce",), "PCE = ការចំណាយប្រើប្រាស់ផ្ទាល់ខ្លួន ជារង្វាស់អតិផរណាដែលធនាគារកណ្តាលអាមេរិកផ្តោតលើ"),
    (("non-farm", "nonfarm"), "NFP = ចំនួនការងារថ្មីក្រៅវិស័យកសិកម្មនៅអាមេរិក"),
    (("unemployment claims", "jobless"), "Unemployment Claims = ចំនួនអ្នកដាក់ពាក្យសុំប្រាក់ឧបត្ថម្ភពេលអត់ការងារ"),
    (("unemployment rate",), "Unemployment Rate = ភាគរយនៃអ្នកគ្មានការងារធ្វើ"),
    (("employment",), "Employment Change = ការផ្លាស់ប្តូរចំនួនអ្នកមានការងារ"),
    (("earnings", "wage"), "Earnings / Wage = ការផ្លាស់ប្តូរប្រាក់ឈ្នួលកម្មករ"),
    (("gdp",), "GDP = ផលិតផលក្នុងស្រុកសរុប វាស់កំណើនសេដ្ឋកិច្ច"),
    (("pmi",), "PMI = ការស្ទង់មតិអ្នកគ្រប់គ្រងការទិញ លើសពី ៥០ មានន័យថាវិស័យកំពុងរីក"),
    (("retail sales",), "Retail Sales = ការលក់រាយ វាស់ការចំណាយរបស់ប្រជាជន"),
    (("fomc",), "FOMC = គណៈកម្មការនៃធនាគារកណ្តាលអាមេរិកដែលកំណត់អត្រាការប្រាក់"),
    (("funds rate", "bank rate", "cash rate", "refinancing rate", "policy rate", "interest rate", "overnight rate"),
     "Interest Rate = អត្រាការប្រាក់គោលដែលធនាគារកណ្តាលកំណត់"),
    (("monetary policy",), "Monetary Policy = គោលនយោបាយរូបិយវត្ថុ (ការប្រាក់ និងលំហូរប្រាក់)"),
    (("press conference",), "Press Conference = សន្និសីទព័ត៌មានពន្យល់ពីការសម្រេចចិត្ត"),
    (("speaks", "testifies"), "Speaks = សុន្ទរកថារបស់មន្ត្រីសំខាន់ ដែលអាចបង្ហាញទិសដៅគោលនយោបាយ"),
    (("trade balance",), "Trade Balance = ជញ្ជីងពាណិជ្ជកម្ម (នាំចេញដកនាំចូល)"),
    (("confidence", "sentiment"), "Consumer Confidence = កម្រិតទំនុកចិត្តលើសេដ្ឋកិច្ច"),
]


def forex_explain(title):
    low = title.lower()
    return next((txt for keys, txt in FOREX_GLOSSARY if any(k in low for k in keys)), None)


FOREX_IMPACT = {"High": "🔴 ខ្ពស់", "Medium": "🟠 មធ្យម", "Low": "🟢 ទាប", "Holiday": "⚪ ថ្ងៃឈប់សម្រាក"}


async def forex_cmd(u, c):
    term = args_text(c)
    if term:  # /forex cpi
        return await u.message.reply_text(
            "📘 " + (forex_explain(term) or "មិនទាន់មានការពន្យល់ទេ។ សាក CPI, PPI, GDP, PMI, NFP, FOMC"))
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
    for t, e in rows[:10]:
        title = e.get("title", "")
        local = t.astimezone(TZ)
        lines.append(f"• {local:%d-%m %H:%M} | {e.get('country', '')} | {FOREX_IMPACT.get(e.get('impact'), '')}")
        lines.append(f"  {title}")
        lines.append(f"  ការព្យាករណ៍: {e.get('forecast') or '-'} | តួលេខមុន: {e.get('previous') or '-'}")
        explain = forex_explain(title)
        if explain:
            lines.append(f"  💡 {explain}")
        lines.append("")
    lines += ["", "ℹ️ ការព្យាករណ៍ និងតួលេខមុនជាការប៉ាន់ស្មាន លទ្ធផលពិតអាចខុសពីនេះ",
              "🔗 https://www.forexfactory.com/calendar"]
    await u.message.reply_text(fit("\n".join(lines)), disable_web_page_preview=True)


def queue_delete(chat_id, msg_id, seconds):
    DATA.setdefault("pending_del", []).append([int(chat_id), int(msg_id), time.time() + seconds, 0])
    save()


async def sweep_deletes(ctx: ContextTypes.DEFAULT_TYPE):
    now = time.time()
    q = DATA.get("pending_del", [])
    size = len(q)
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
    DATA["pending_del"] = keep + q[size:]  # រក្សាសារដែលចូលបញ្ជីពេលកំពុងលុប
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
    if not msg or u.edited_message or chat.type not in ("group", "supergroup"):
        return
    queue_delete(chat.id, msg.message_id, MEMBER_DELETE_SECONDS)
    if user and not user.is_bot:
        DATA.setdefault("seen", {}).setdefault(str(chat.id), {})[str(user.id)] = {
            "t": time.time(), "name": user.full_name}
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
        if msg and not u.edited_message:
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
    "😄 ជជែក: /fun /hello /joke /riddle /quote /roast /compliment /truth /dare /wouldyou /fact",
    "⚽ កីឡា: /sport",
    "🍲 ម្ហូប: /food",
    "🩺 សុខភាព: /health /exercise /diet /bmr",
    "📰 ព័ត៌មាន: /news /tech /weather /exchange /gold /stock /crypto /today /holiday /trend",
    "🔮 ហោរាសាស្ត្រ: /horoscope",
    "💹 Forex: /forex",
    "🎮 ល្បែង: /quiz /guess /dice /coin /rps /wordgame /math /story /poll /rank /reveal",
    "🛠 ឧបករណ៍: /location /live /calendar /translate /define /calc /convert /remind /timer /time /summary /search /ask",
    "👥 ក្រុម: /rules /welcome /birthday /admin /report /warn /mute /stats /daily /help",
    "🛡 សុវត្ថិភាព (admin): /security /allow /disallow /blockword /lockdown",
])


async def help_cmd(u, c): await u.message.reply_text(HELP)


# ---------------------------------------------------------------- text handler
async def on_text(u: Update, c: ContextTypes.DEFAULT_TYPE):
    m = u.message
    if not m or not m.text:
        return
    cid, usr = str(u.effective_chat.id), u.effective_user
    if u.effective_chat.type in ("group", "supergroup"):
        if cid not in DATA["daily"] and cid not in DATA.get("daily_off", {}):
            DATA["daily"][cid] = True
            save()
    st = DATA["stats"].setdefault(cid, {}).setdefault(str(usr.id), {"name": usr.full_name, "n": 0})
    st["n"] += 1
    st["name"] = usr.full_name
    h = HISTORY.setdefault(u.effective_chat.id, [])
    h.append(f"{usr.full_name}: {m.text}")
    del h[:-200]
    if st["n"] % 20 == 0:
        save()
    word = m.text.strip().lower()
    if word in FUN_WORDS:
        return await play(u, c, FUN_WORDS[word])
    if word == "លេង":
        return await fun_cmd(u, c)
    ans = c.chat_data.get("answer")
    if ans:
        if m.text.strip().lower() == ans[0].lower():
            c.chat_data.pop("answer")
            add_score(u.effective_chat.id, usr, 2)
            return await m.reply_text(f"✅ ត្រូវហើយ {usr.full_name}! (+2 ពិន្ទុ)")
        if m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id == c.bot.id:
            return await m.reply_text(f"❌ ខុសហើយ {usr.full_name}! ព្យាយាមម្តងទៀត ឬវាយ /reveal ដើម្បីមើលចម្លើយ")
    me = c.bot.username
    replied = m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id == c.bot.id
    if u.effective_chat.type == "private" or f"@{me}".lower() in m.text.lower() or replied:
        q = m.text.replace(f"@{me}", "").strip()
        recent = "\n".join(h[-12:-1])
        r = await ai(f"ការសន្ទនាថ្មីៗ៖\n{recent}\n\nឆ្លើយទៅ {usr.full_name}៖ {q}",
                     system=SYSTEM + " ប្រើពាក្យពេចន៍ថ្មីៗ កុំឆ្លើយជាន់ទម្រង់ដដែល។")
        if r:
            h.append(f"Koval: {r}")
        await m.reply_text(fit(r) if r else random.choice(["😄 ហ៊ាស! ខ្ញុំនៅទីនេះ វាយ /help មើលអ្វីដែលខ្ញុំអាចធ្វើបាន",
                                               "🤖 ហៅខ្ញុំមែនទេ? សាកវាយ /joke ឬ /quiz មើល!"]))


# ---------------------------------------------------------------- [16] សុវត្ថិភាពក្រុម
FLOOD_MAX, FLOOD_SECONDS, FLOOD_MUTE = 5, 5, 10 * 60   # លើស ៥ សារក្នុង ៥ វិនាទី -> mute ១០ នាទី
CAPTCHA_SECONDS = 120
RAID_JOINS, RAID_FLOODERS, RAID_WINDOW = 8, 4, 60      # ចូល ៨ នាក់ ឬ flood ៤ នាក់ ក្នុង ៦០ វិនាទី
LOCK_SECONDS = 10 * 60

FEATURES = {"flood": "Anti-Flood", "link": "Anti-Link", "forward": "Anti-Forward",
            "words": "Blocklist ពាក្យ", "captcha": "CAPTCHA", "raid": "Anti-Raid"}
DEFAULT_BLOCK = ["ចុចលីងទទួលរង្វាន់", "ចុចតំណទទួលរង្វាន់", "ចុចទីនេះទទួលរង្វាន់", "ចំណេញ ១០០%",
                 "free usdt", "free bitcoin", "claim your prize", "claim airdrop", "double your money",
                 "crypto giveaway"]
URL_RE = re.compile(r"(?:https?://|www\.)[!-;=?-~]+|(?<![a-z0-9-])(?:[a-z0-9-]+\.)+(?:com|net|org|kh|io|co|me|info|"
                    r"xyz|ly|be|gl|cc|top|vip|site|online|shop|app|link|ru|tk|biz)(?![a-z0-9-])(?:/[!-;=?-~]*)?", re.I)
FLOOD, RECENT_FLOODERS, RECENT_JOINS = {}, {}, {}


def sec(chat_id):
    return DATA.setdefault("security", {}).setdefault(str(chat_id), {})


def enabled(chat_id, feature):
    return sec(chat_id).get(feature, True)


def normalize(text):
    """អក្សរតូច និងលុបតួអក្សរមើលមិនឃើញ (zero-width) ដែលប្រើដើម្បីគេចពី filter"""
    return " ".join(re.sub("[\u200b-\u200f\u2060\ufeff]", "", text or "").lower().split())


def has_word(text, word):
    word = normalize(word)
    if not word:
        return False
    if word.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None
    return word.replace(" ", "") in text.replace(" ", "")


def message_links(msg):
    links = URL_RE.findall(msg.text or msg.caption or "")
    for entities, parse in ((msg.entities, msg.parse_entity), (msg.caption_entities, msg.parse_caption_entity)):
        for e in entities or []:
            if e.type == "text_link":
                links.append(e.url)
            elif e.type == "url":
                url = parse(e)
                if not URL_RE.search(url):  # regex រកមិនឃើញ ទើបបន្ថែម
                    links.append(url)
    return links


def domain_of(link):
    try:
        host = urlparse(link if "://" in link else "http://" + link).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def link_allowed(link, allowed):
    host = domain_of(link)
    return any(host == d or host.endswith("." + d) for d in allowed)


def bad_forward(msg, chat_id):
    """Forward ពី channel ឬក្រុមផ្សេង ដែលមិនក្នុងបញ្ជីអនុញ្ញាត"""
    origin = getattr(msg, "forward_origin", None)
    src = getattr(origin, "chat", None) or getattr(origin, "sender_chat", None)
    if not src or src.id == chat_id:
        return False
    allowed = sec(chat_id).get("channels", [])
    return str(src.id) not in allowed and (src.username or "").lower() not in allowed


def violation(msg, chat_id):
    """ត្រឡប់ (មូលហេតុ, ban ភ្លាមឬអត់) ឬ None"""
    s = sec(chat_id)
    if enabled(chat_id, "words"):
        text = normalize(msg.text or msg.caption)
        if any(has_word(text, w) for w in s.get("ban_words", [])):
            return "ប្រើពាក្យហាមឃាត់ធ្ងន់", True
        if any(has_word(text, w) for w in DEFAULT_BLOCK + s.get("words", [])):
            return "ប្រើពាក្យហាមឃាត់ ឬសង្ស័យថាបោកប្រាស់", False
    if enabled(chat_id, "forward") and bad_forward(msg, chat_id):
        return "មិនអនុញ្ញាតឱ្យ forward ពី channel/ក្រុមផ្សេង", False
    if enabled(chat_id, "link") and any(not link_allowed(x, s.get("domains", [])) for x in message_links(msg)):
        return "មិនអនុញ្ញាតឱ្យផ្ញើតំណក្នុងក្រុម", False
    return None


def flood_hit(chat_id, user_id, msg):
    """ត្រឡប់បញ្ជី message_id បើលើសកំណត់"""
    now = time.time()
    q = [x for x in FLOOD.get((chat_id, user_id), []) if now - x[0] <= FLOOD_SECONDS]
    q.append((now, msg.message_id, msg.media_group_id or msg.message_id))  # album រាប់ជា ១
    FLOOD[(chat_id, user_id)] = q
    if len({x[2] for x in q}) <= FLOOD_MAX:
        return []
    FLOOD.pop((chat_id, user_id))
    return [x[1] for x in q]


async def remove(bot, chat_id, msg_id):
    try:
        await bot.delete_message(chat_id, msg_id)
    except Exception as e:
        print(f"[សុវត្ថិភាព] លុបមិនបាន {msg_id}: {e!r}")


async def moderate(u: Update, c: ContextTypes.DEFAULT_TYPE):
    msg, chat, user = u.effective_message, u.effective_chat, u.effective_user
    if not msg or not user or msg.is_automatic_forward or msg.new_chat_members or msg.left_chat_member:
        return
    if msg.sender_chat and msg.sender_chat.id == chat.id:  # admin អនាមិក
        return
    flooded = []
    if enabled(chat.id, "flood") and not u.edited_message:
        flooded = flood_hit(chat.id, user.id, msg)
    bad = violation(msg, chat.id)
    if not flooded and not bad:
        return
    try:
        if await is_admin(u, c):
            return
    except Exception as e:
        print(f"[សុវត្ថិភាព] ពិនិត្យ admin មិនបាន: {e!r}")
        return

    for mid in flooded or [msg.message_id]:
        await remove(c.bot, chat.id, mid)

    if msg.sender_chat:  # ផ្ញើក្នុងនាម channel
        await c.bot.send_message(chat.id, f"⛔ {msg.sender_chat.title}៖ សារត្រូវបានលុប")
        raise ApplicationHandlerStop

    extra, parse = "", "HTML"
    reason, ban = bad or ("ផ្ញើសារញឹកពេក", False)
    try:
        if ban:
            await c.bot.ban_chat_member(chat.id, user.id)
            extra = "🚫 បាន Ban"
        elif flooded:
            await c.bot.restrict_chat_member(chat.id, user.id, ChatPermissions(can_send_messages=False),
                                             until_date=dt.datetime.now(dt.timezone.utc)
                                             + dt.timedelta(seconds=FLOOD_MUTE))
            extra = f"🔇 បិទសំឡេង {FLOOD_MUTE // 60} នាទី"
        else:
            n, muted = await add_warning(c.bot, chat.id, user.id)
            extra = f"⚠️ ព្រមាន ({n}/3)" + ("\n🔇 បិទសំឡេង ១ ម៉ោង" if muted else "")
    except Exception as e:
        print(f"[សុវត្ថិភាព] ចាត់វិធានការមិនបាន: {e!r}")
    offenders = c.chat_data.setdefault("link_offenders", {})
    try:
        notice = await c.bot.send_message(chat.id, f"⛔ {user.mention_html()} {reason}\n{extra}", parse_mode=parse)
        offenders[notice.message_id] = (user.id, user.full_name)
    except Exception as e:
        print(f"[សុវត្ថិភាព] ផ្ញើសារព្រមានមិនបាន: {e!r}")
    while len(offenders) > 100:
        offenders.pop(next(iter(offenders)))

    if flooded and enabled(chat.id, "raid"):
        now = time.time()
        who = RECENT_FLOODERS.setdefault(chat.id, {})
        who[user.id] = now
        if sum(now - t <= RAID_WINDOW for t in who.values()) >= RAID_FLOODERS:
            await lock_chat(c.bot, chat.id, "មានការ spam ព្រមគ្នាច្រើននាក់")
    raise ApplicationHandlerStop


# ---- Lockdown
async def lock_chat(bot, chat_id, reason):
    locks = DATA.setdefault("locks", {})
    cid = str(chat_id)
    if cid in locks:
        locks[cid]["until"] = time.time() + LOCK_SECONDS
        save()
        return True
    try:
        info = await bot.get_chat(chat_id)
        old = info.permissions.to_dict() if info.permissions else {"can_send_messages": True}
        await bot.set_chat_permissions(chat_id, ChatPermissions.no_permissions(),
                                       use_independent_chat_permissions=True)
    except Exception as e:
        print(f"[lockdown] បិទក្រុមមិនបាន {chat_id}: {e!r}")
        return False
    locks[cid] = {"until": time.time() + LOCK_SECONDS, "perms": old}
    save()
    await bot.send_message(chat_id, f"🚨 LOCKDOWN៖ {reason}\nបិទការផ្ញើសារ {LOCK_SECONDS // 60} នាទី "
                                    "(admin៖ /lockdown off ដើម្បីបើកវិញ)")
    return True


async def unlock_chat(bot, chat_id):
    lock = DATA.get("locks", {}).get(str(chat_id))
    if not lock:
        return False
    try:
        await bot.set_chat_permissions(chat_id, ChatPermissions.de_json(dict(lock["perms"]), bot),
                                       use_independent_chat_permissions=True)
    except Exception as e:
        print(f"[lockdown] បើកក្រុមមិនបាន {chat_id}: {e!r}")
        return False
    DATA["locks"].pop(str(chat_id), None)
    save()
    await bot.send_message(chat_id, "✅ ស្ថានការណ៍ស្ងប់ហើយ ក្រុមបើកវិញ")
    return True


# ---- CAPTCHA
async def kick(bot, chat_id, user_id):
    await bot.ban_chat_member(chat_id, user_id)
    await bot.unban_chat_member(chat_id, user_id)  # អាចចូលម្តងទៀតបាន


async def start_captcha(bot, chat_id, user):
    a, b = random.randint(2, 9), random.randint(2, 9)
    choices = random.sample([n for n in range(4, 19) if n != a + b], 3) + [a + b]
    random.shuffle(choices)
    try:
        await bot.restrict_chat_member(chat_id, user.id, ChatPermissions.no_permissions())
    except Exception as e:
        print(f"[captcha] គ្មានសិទ្ធិរឹតបន្តឹង: {e!r}")
        return False
    buttons = InlineKeyboardMarkup([[InlineKeyboardButton(str(n), callback_data=f"cap:{user.id}:{n}")
                                     for n in choices]])
    m = await bot.send_message(
        chat_id, f"👋 {user.mention_html()} សូមបញ្ជាក់ថាអ្នកមិនមែនជា bot ក្នុង {CAPTCHA_SECONDS // 60} នាទី\n"
                 f"🧮 {a} + {b} = ?", parse_mode="HTML", reply_markup=buttons)
    DATA.setdefault("captcha", {})[f"{chat_id}:{user.id}"] = {
        "answer": a + b, "msg": m.message_id, "until": time.time() + CAPTCHA_SECONDS, "tries": 0}
    save()
    return True


async def captcha_button(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q, chat, user = u.callback_query, u.effective_chat, u.effective_user
    _, uid, choice = q.data.split(":")
    if user.id != int(uid):
        return await q.answer("ប៊ូតុងនេះមិនមែនសម្រាប់អ្នកទេ", show_alert=True)
    key = f"{chat.id}:{uid}"
    item = DATA.get("captcha", {}).get(key)
    if not item:
        return await q.answer("ផុតកំណត់ហើយ")
    if int(choice) != item["answer"]:
        item["tries"] += 1
        save()
        if item["tries"] < 3:
            return await q.answer("❌ ខុស សាកម្តងទៀត", show_alert=True)
        DATA["captcha"].pop(key)
        save()
        await q.answer("❌ ខុស ៣ ដង")
        await remove(c.bot, chat.id, item["msg"])
        return await kick(c.bot, chat.id, user.id)
    DATA["captcha"].pop(key, None)  # ឆ្លើយត្រូវ៖ ដកចេញពីបញ្ជី kick ភ្លាម
    save()
    try:
        lock = DATA.get("locks", {}).get(str(chat.id))
        perms = (ChatPermissions.de_json(dict(lock["perms"]), c.bot) if lock
                 else (await c.bot.get_chat(chat.id)).permissions)
        await c.bot.restrict_chat_member(chat.id, user.id, perms or ChatPermissions.all_permissions(),
                                         use_independent_chat_permissions=True)
    except Exception as e:
        print(f"[captcha] បើកសិទ្ធិមិនបាន {user.id}: {e!r}")
        return await q.answer("✅ ត្រូវហើយ ប៉ុន្តែសូមប្រាប់ admin ឱ្យបើកសិទ្ធិ", show_alert=True)
    await q.answer("✅ ត្រឹមត្រូវ")
    await remove(c.bot, chat.id, item["msg"])
    await send_welcome(c.bot, chat.id, user)


async def security_sweep(ctx: ContextTypes.DEFAULT_TYPE):
    """Kick អ្នកដែលមិនផ្ទៀងផ្ទាត់ទាន់ពេល និងបើក lockdown ដែលផុតកំណត់"""
    now = time.time()
    for key, item in list(DATA.get("captcha", {}).items()):
        if item["until"] > now:
            continue
        chat_id, user_id = (int(x) for x in key.split(":"))
        DATA["captcha"].pop(key, None)
        save()
        await remove(ctx.bot, chat_id, item["msg"])
        try:
            m = await ctx.bot.get_chat_member(chat_id, user_id)
            if m.status != "restricted" or m.can_send_messages:  # admin បានបើកសិទ្ធិ ឬចេញហើយ
                continue
            await kick(ctx.bot, chat_id, user_id)
        except Exception as e:
            print(f"[captcha] kick មិនបាន {user_id}: {e!r}")
    for cid, lock in list(DATA.get("locks", {}).items()):
        if lock["until"] <= now:
            await unlock_chat(ctx.bot, int(cid))


# ---- commands (admin)
async def security_cmd(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    cid = u.effective_chat.id
    if len(c.args) == 2 and c.args[0] in FEATURES and c.args[1] in ("on", "off"):
        sec(cid)[c.args[0]] = c.args[1] == "on"
        save()
    lines = ["🛡 សុវត្ថិភាពក្រុម"]
    try:
        me = await c.bot.get_chat_member(cid, c.bot.id)
        for attr, label in (("can_delete_messages", "លុបសារ"), ("can_restrict_members", "Ban/Restrict")):
            ok = me.status == "administrator" and getattr(me, attr, False)
            lines.append(f"{'✅' if ok else '⚠️ ខ្វះ'} សិទ្ធិ bot៖ {label}")
    except Exception as e:
        print(f"[សុវត្ថិភាព] ពិនិត្យសិទ្ធិមិនបាន: {e!r}")
    lines += [f"{'✅' if enabled(cid, k) else '❌'} {name} ({k})" for k, name in FEATURES.items()]
    lines += ["", "បើក/បិទ៖ /security flood off",
              "អនុញ្ញាតតំណ/channel៖ /allow youtube.com ឬ /allow @channel",
              "ដកចេញ៖ /disallow youtube.com",
              "ពាក្យហាម៖ /blockword add ពាក្យ | ban ពាក្យ | del ពាក្យ | list",
              "បិទក្រុមបន្ទាន់៖ /lockdown on | off",
              "ហាម save/forward៖ /checkprivacy"]
    await u.message.reply_text("\n".join(lines))


async def allow_cmd(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    s = sec(u.effective_chat.id)
    removing = u.message.text.startswith("/disallow")
    value = args_text(c).lower()
    if value:
        if value.startswith("@") or re.fullmatch(r"-?\d+", value):
            key, value = "channels", value.lstrip("@")
        elif "t.me/" in value:
            return await u.message.reply_text("សម្រាប់ channel សូមប្រើ @username")
        else:
            key, value = "domains", domain_of(value)
        if "." not in value and key == "domains":
            return await u.message.reply_text("ប្រើ៖ /allow youtube.com ឬ /allow @channel")
        items = s.setdefault(key, [])
        if removing and value in items:
            items.remove(value)
        elif not removing and value not in items:
            items.append(value)
        save()
    await u.message.reply_text(fit(f"✅ Domain អនុញ្ញាត៖ {', '.join(s.get('domains', [])) or '-'}\n"
                                   f"📢 Channel អនុញ្ញាត៖ {', '.join(s.get('channels', [])) or '-'}"))


async def blockword_cmd(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    s = sec(u.effective_chat.id)
    action = c.args[0].lower() if c.args else "list"
    word = normalize(" ".join(c.args[1:]))
    if action in ("add", "ban", "del") and word:
        for key in ("words", "ban_words"):
            if word in s.get(key, []):
                s[key].remove(word)
        if action != "del":
            s.setdefault("words" if action == "add" else "ban_words", []).append(word)
        save()
        return await u.message.reply_text("✅ បានកែបញ្ជីពាក្យ")
    await u.message.reply_text(fit(f"🚫 លុប + ព្រមាន៖ {', '.join(s.get('words', [])) or '-'}\n"
                                   f"⛔ Ban ភ្លាម៖ {', '.join(s.get('ban_words', [])) or '-'}\n"
                                   f"📋 ពាក្យ scam មានស្រាប់៖ {', '.join(DEFAULT_BLOCK)}\n\n"
                                   "ប្រើ៖ /blockword add|ban|del ពាក្យ"))


async def lockdown_cmd(u, c):
    if u.effective_chat.type == "private" or not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ក្នុងក្រុមប៉ុណ្ណោះ")
    a = args_text(c).lower()
    if a == "on":
        if not await lock_chat(c.bot, u.effective_chat.id, "admin បានបើក"):
            await u.message.reply_text("ធ្វើមិនបាន (Bot ត្រូវមានសិទ្ធិ Restrict members)")
    elif a == "off":
        if not await unlock_chat(c.bot, u.effective_chat.id):
            await u.message.reply_text("ក្រុមមិនបានបិទដោយ bot ទេ")
    else:
        await u.message.reply_text("ប្រើ៖ /lockdown on | off")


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
    "reveal": reveal, "fun": fun_cmd,
    "security": security_cmd, "allow": allow_cmd, "disallow": allow_cmd, "blockword": blockword_cmd,
    "lockdown": lockdown_cmd,
    "stock": stock, "calendar": calendar_cmd, "food": food_cmd, "forex": forex_cmd, "location": share_location_cmd, "live": live_cmd, "chatid": chatid, "checkdel": checkdel, "checkprivacy": checkprivacy_cmd, "testdaily": testdaily_cmd, "activity": activity_cmd, "horoscope": horoscope_cmd, "health": health_menu, "exercise": exercise, "diet": diet, "bmr": bmr,
}


# ---------------------------------------------------------------- access control
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)  # លេខ Telegram ID របស់អ្នក (ប្រើក្នុង chat ផ្ទាល់)


def allowed_chat_ids():
    raw = os.getenv("ALLOWED_CHAT_IDS") or os.getenv("DAILY_CHAT_IDS", "")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()}





SLOW_COMMANDS = {"ask", "search", "news", "tech", "sport", "summary", "stock", "today", "trend", "daily"}


async def set_menu(app):
    try:
        await app.bot.set_my_commands([BotCommand(k, v) for k, v in (
            ("fun", "🎉 លេងកម្សាន្ត"), ("live", "👥 Live Location រួមគ្នា"), ("location", "📍 ចែករំលែកទីតាំង"),
            ("weather", "🌤 អាកាសធាតុ"), ("news", "📰 ព័ត៌មាន"), ("search", "🔎 ស្វែងរក"),
            ("calendar", "🗓 ប្រតិទិនខ្មែរ"), ("help", "🤖 បញ្ជី Command ទាំងអស់"))])
    except Exception as e:
        print(f"[ម៉ឺនុយ] {e!r}")


async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    print(f"[កំហុស] {ctx.error!r}")
    traceback.print_exception(type(ctx.error), ctx.error, ctx.error.__traceback__)


def main():
    if not BOT_TOKEN:
        raise SystemExit("សូមកំណត់ BOT_TOKEN (export BOT_TOKEN=xxxx)")
    # protect_content=True ត្រូវបានអនុវត្តលើសារ bot ទាំងអស់ (reply, send_message, poll ...)
    # ដោយមិនចាំបាច់ដាក់ក្នុងគ្រប់ reply_text
    defaults = Defaults(tzinfo=TZ, protect_content=True)
    app = (Application.builder()
           .bot(AutoDeleteBot(token=BOT_TOKEN, defaults=defaults))
           .post_init(set_menu)
           .build())
    app.add_handler(MessageHandler(filters.ALL, guard), group=-2)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, moderate), group=-1)
    app.add_handler(CallbackQueryHandler(captcha_button, pattern="^cap:"))
    for name, fn in COMMANDS.items():
        app.add_handler(CommandHandler(name, fn, filters=filters.UpdateType.MESSAGE,
                                       block=name not in SLOW_COMMANDS))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_member))
    app.add_handler(MessageHandler(filters.LOCATION, on_location))
    app.add_handler(CallbackQueryHandler(live_button, pattern="^live:"))
    app.add_handler(CallbackQueryHandler(fun_button, pattern="^fun:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text, block=False))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, schedule_delete), group=1)
    app.add_error_handler(on_error)
    app.job_queue.run_daily(daily_job, dt.time(7, 0, tzinfo=TZ))
    app.job_queue.run_daily(inactive_sweep, dt.time(6, 0, tzinfo=TZ))
    app.job_queue.run_repeating(security_sweep, interval=15, first=10)
    app.job_queue.run_repeating(sweep_deletes, interval=30, first=15)
    print(f"[ការកំណត់] OWNER_ID={OWNER_ID} ក្រុមអនុញ្ញាត={sorted(allowed_chat_ids())}")
    print("Koval bot កំពុងដំណើរការ...")
    app.run_polling()


if __name__ == "__main__":
    main()

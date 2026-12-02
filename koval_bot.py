"""
Koval Bot - Telegram Group Bot (50 commands, protected content)
Install:  pip install -r requirements.txt
Run:      BOT_TOKEN=xxxx python koval_bot.py
Optional: ANTHROPIC_API_KEY=xxxx  (សម្រាប់ /ask, /summary និងជជែកឆ្លាតវៃ)
"""
import asyncio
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

import httpx
from telegram import ChatPermissions, Update
from telegram.ext import (Application, CommandHandler, ContextTypes, Defaults,
                          ExtBot, MessageHandler, filters)

BOT_DELETE_SECONDS = 5 * 60 * 60        # សារ bot លុបបន្ទាប់ពី 5 ម៉ោង
MEMBER_DELETE_SECONDS = 24 * 60 * 60  # សារសមាជិកក្នុងក្រុម លុបបន្ទាប់ពី 24 ម៉ោង
NO_DELETE = {"sendPoll"}   # មិនលុប poll ព្រោះលុបហើយ vote ក៏បាត់

from khmer_food import FOODS

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
AI_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "claude-sonnet-5-5")
FINNHUB_KEY = os.getenv("FINNHUB_KEY", "").strip()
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


async def ai(prompt, system=SYSTEM):
    if not AI_KEY:
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01"},
                json={"model": AI_MODEL, "max_tokens": 700, "system": system,
                      "messages": [{"role": "user", "content": prompt}]})
            return r.json()["content"][0]["text"]
    except Exception:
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
QUOTES = ["ជោគជ័យចាប់ផ្តើមពីជំហានតូចមួយ 🚶", "កុំបោះបង់ ព្រោះថ្ងៃស្អែកអាចជាថ្ងៃដ៏ល្អ ☀️",
          "ការខិតខំជាមេរៀនល្អជាងគេ 💪", "អ្នកដែលរៀនមិនដែលចាញ់ 📚",
          "ធ្លាក់ប្រាំពីរដង ក្រោកប្រាំបីដង 🔥"]
ROASTS = ["{n} ងងុយដេកជាងឆ្មាទៀត 😹", "{n} ឆាត់ម៉ោងលឿនជាង Wi-Fi ទៀត 🤭",
          "{n} ចូលចិត្តសន្យា ប៉ុន្តែយឺតជាងអណ្តើក 🐢"]
COMPLIMENTS = ["{n} ជាមនុស្សដ៏អស្ចារ្យ! 🌟", "{n} ញញឹមស្រស់ណាស់ 😊",
               "{n} ជាអ្នកដែលធ្វើឱ្យក្រុមកាន់តែសប្បាយ 🎉", "{n} ឆ្លាតខ្លាំងណាស់ 🧠"]
TRUTHS = ["អ្វីដែលអ្នកខ្មាសជាងគេ?", "មនុស្សដំបូងដែលអ្នកស្រលាញ់ជានរណា?",
          "កុហកធំបំផុតដែលអ្នកធ្លាប់និយាយ?", "ចំណូលចិត្តសម្ងាត់របស់អ្នកគឺអ្វី?"]
DARES = ["ផ្ញើសារសំឡេងច្រៀងចម្រៀង ១ ឃ្លា 🎤", "ដូរ Profile ជារូបកំប្លែង ១ ម៉ោង 🤡",
         "សរសើរមនុស្សម្នាក់ក្នុងក្រុម ៣ ឃ្លា 💬", "ផ្ញើ Sticker ដែលអ្នកចូលចិត្តបំផុត 😆"]
WOULDYOU = ["ជ្រើសរើស៖ មានលុយច្រើនតែគ្មានមិត្ត 💰 ឬ មានមិត្តច្រើនតែគ្មានលុយ 👫?",
            "ជ្រើសរើស៖ ហោះបាន ✈️ ឬ មើលមិនឃើញខ្លួន 👻?",
            "ជ្រើសរើស៖ ញ៉ាំតែមីមួយជីវិត 🍜 ឬ ញ៉ាំតែបាយមួយជីវិត 🍚?"]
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


# ---------------------------------------------------------------- [1] chat fun
async def hello(u, c):
    await u.message.reply_text(f"សួស្តី {u.effective_user.first_name}! 👋 ខ្ញុំគឺ Koval សូមស្វាគមន៍ 🎉")


async def joke(u, c): await u.message.reply_text(random.choice(JOKES))
async def quote(u, c): await u.message.reply_text(random.choice(QUOTES))
async def fact(u, c): await u.message.reply_text("💡 " + random.choice(FACTS))
async def truth(u, c): await u.message.reply_text("🫣 Truth: " + random.choice(TRUTHS))
async def dare(u, c): await u.message.reply_text("😈 Dare: " + random.choice(DARES))
async def wouldyou(u, c): await u.message.reply_text("🤔 " + random.choice(WOULDYOU))


def target_name(u):
    r = u.message.reply_to_message
    return (r.from_user.first_name if r else u.effective_user.first_name)


async def roast(u, c): await u.message.reply_text(random.choice(ROASTS).format(n=target_name(u)))
async def compliment(u, c): await u.message.reply_text(random.choice(COMPLIMENTS).format(n=target_name(u)))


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
async def send_feed(u, title, url, n=5):
    try:
        items = await rss(url, n)
        titles = await asyncio.gather(*[to_km(t) for t, _ in items])
        await u.message.reply_text(title + "\n\n" + "\n\n".join(f"• {tt}\n{l}" for tt, (_, l) in zip(titles, items)),
                                   disable_web_page_preview=True)
    except Exception:
        await u.message.reply_text("មិនអាចទាញព័ត៌មានបានទេ 😢")


KH_FEEDS = [("Nokor Wat News", "https://nokorwatnews.com/feed"),
            ("Khmer Breaking News", "https://kbn.news/feed")]


async def to_km(text):
    try:
        d = await get_json("https://api.mymemory.translated.net/get", q=text[:450], langpair="en|km")
        return d["responseData"]["translatedText"] or text
    except Exception:
        return text


async def news(u, c):
    lines = ["📰 ព័ត៌មានថ្ងៃនេះ", "", "🇰🇭 ព័ត៌មានខ្មែរ"]
    for name, url in KH_FEEDS:
        try:
            items = await rss(url, 3)
            lines.append(f"\n{name}:")
            lines += [f"• {t}\n{l}" for t, l in items]
        except Exception:
            lines.append(f"\n{name}: មិនអាចទាញបាន")
    try:
        items = await rss("https://feeds.bbci.co.uk/news/world/rss.xml", 3)
        lines.append("\n🌍 ព័ត៌មានអន្តរជាតិ (សង្ខេប)")
        summary = None
        if AI_KEY:
            summary = await ai("សង្ខេបព័ត៌មានអន្តរជាតិទាំងនេះជាភាសាខ្មែរ ៣ ចំណុចខ្លីៗ (មិនដាក់តំណ):\n"
                               + "\n".join(t for t, _ in items))
        if summary:
            lines.append(summary)
        else:
            titles = await asyncio.gather(*[to_km(t) for t, _ in items])
            lines += [f"• {tt}" for tt in titles]
    except Exception:
        pass
    await u.message.reply_text("\n".join(lines), disable_web_page_preview=True)


async def tech(u, c): await send_feed(u, "💻 បច្ចេកវិទ្យា", "https://feeds.bbci.co.uk/news/technology/rss.xml")
SPORT_LEAGUES = [("🏴 Premier League", "eng.1"), ("🇪🇸 La Liga", "esp.1"),
                 ("🇮🇹 Serie A", "ita.1"), ("🇩🇪 Bundesliga", "ger.1"),
                 ("🇫🇷 Ligue 1", "fra.1"), ("🏆 Champions League", "uefa.champions")]


LEAGUE_LABELS = {"eng.1": "🏴 Premier League", "esp.1": "🇪🇸 La Liga", "ita.1": "🇮🇹 Serie A",
                 "ger.1": "🇩🇪 Bundesliga", "fra.1": "🇫🇷 Ligue 1", "uefa.champions": "🏆 Champions League",
                 "uefa.europa": "🇪🇺 Europa League", "ned.1": "🇳🇱 Eredivisie", "por.1": "🇵🇹 Primeira Liga",
                 "usa.1": "🇺🇸 MLS", "sau.1": "🇸🇦 Saudi Pro League", "afc.champions": "🌏 AFC Champions League",
                 "tha.1": "🇹🇭 Thai League 1", "vnm.1": "🇻🇳 V.League 1"}


async def upcoming_matches(days):
    now = dt.datetime.now(TZ)
    rng = f"{now:%Y%m%d}-{(now + dt.timedelta(days=days)):%Y%m%d}"
    rows = []
    for slug, label in LEAGUE_LABELS.items():
        try:
            d = await get_json(f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard", dates=rng)
        except Exception as e:
            print(f"[sport] {slug} failed: {e!r}")
            continue
        for ev in d.get("events", []):
            try:
                comp = ev["competitions"][0]
                a = comp["competitors"][0]["team"]["displayName"]
                b = comp["competitors"][1]["team"]["displayName"]
                t = dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(TZ)
            except Exception as e:
                print(f"[sport] parse {slug}: {e!r}")
                continue
            if t >= now - dt.timedelta(hours=2):
                rows.append((t, label, a, b))
    rows.sort(key=lambda x: x[0])
    return rows[:20]


async def sport(u, c):
    raw = args_text(c)
    days = min(max(int(raw), 1), 7) if raw.isdigit() else 3
    rows = await upcoming_matches(days)
    lines = [f"⚽ ការប្រកួតសំខាន់ៗ ({kh_num(days)} ថ្ងៃខាងមុខ)", ""]
    if not rows:
        lines.append("គ្មានការប្រកួតក្នុងរយៈពេលនេះទេ")
    for t, label, a, b in rows:
        lines.append(f"• ថ្ងៃ{KH_DAYS[t.weekday()]} ទី{kh_num(t.day)} ខែ{KH_MONTHS[t.month - 1]} "
                     f"ម៉ោង {kh_num(t.strftime('%H:%M'))}")
        lines.append(f"  {label}: {a} 🆚 {b}")
    lines += ["", "📰 ព័ត៌មានកីឡាសង្ខេប"]
    try:
        items = await rss("https://feeds.bbci.co.uk/sport/rss.xml", 3)
        titles = await asyncio.gather(*[to_km(t) for t, _ in items])
        lines += [f"• {tt}" for tt in titles]
    except Exception:
        lines.append("មិនអាចទាញព័ត៌មានកីឡាបានទេ")
    lines += ["", "🔗 ព័ត៌មានបន្ថែម និងលទ្ធផល:",
              "Soccerway: https://www.soccerway.com/",
              "Thscore: https://www.thscore.com/",
              "NowGoal: https://www.nowgoal.com/",
              "", "💡 វាយ /sport 7 ដើម្បីមើលការប្រកួត ៧ ថ្ងៃ"]
    await u.message.reply_text("\n".join(lines), disable_web_page_preview=True)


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
        print(f"[weather] open-meteo failed for {name}: {e!r}; trying wttr.in")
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
            print(f"[weather] /weather failed: {e!r}")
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
            print(f"[weather] location failed: {e!r}")
            await u.message.reply_text("មិនអាចទាញអាកាសធាតុបានទេ 😢")
        return
    if sh and (now - sh).total_seconds() <= 300:
        await u.message.reply_text(
            f"📍 {u.effective_user.first_name} បានចែករំលែកទីតាំង\n"
            f"កូអរដោនេ: {loc.latitude:.5f}, {loc.longitude:.5f}\n"
            f"🗺 OpenStreetMap: https://www.openstreetmap.org/?mlat={loc.latitude}&mlon={loc.longitude}#map=16/{loc.latitude}/{loc.longitude}\n"
            f"🌐 Google Maps: https://www.google.com/maps/search/?api=1&query={loc.latitude},{loc.longitude}",
            disable_web_page_preview=True)


async def exchange(u, c):
    try:
        r = (await get_json("https://open.er-api.com/v6/latest/USD"))["rates"]
        lines = [f"1 USD = {r[k]:,.2f} {k}" for k in ("KHR", "THB", "VND", "EUR", "JPY", "CNY", "GBP")]
        await u.message.reply_text("💱 អត្រាប្តូរប្រាក់\n" + "\n".join(lines))
    except Exception:
        await u.message.reply_text("មិនអាចទាញអត្រាប្តូរប្រាក់បានទេ 😢")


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


async def holiday(u, c):
    n = dt.datetime.now(TZ)
    up = sorted((k, v) for k, v in HOLIDAYS_KH.items() if k >= n.strftime("%m-%d"))
    up = up[:3] or sorted(HOLIDAYS_KH.items())[:3]
    await u.message.reply_text("🎌 ថ្ងៃបុណ្យជិតមកដល់\n" + "\n".join(f"• {k}: {v}" for k, v in up))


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
            print(f"[trend] no data for {day:%Y-%m-%d}: {e!r}")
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
        print(f"[trend] parse error: {e!r}")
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
    g = "https://www.google.com/search?q=" + url_quote(q or "")
    if not q:
        return await u.message.reply_text(f"ប្រើ៖ /ask <សំណួរ>\n🌐 ស្វែងរកក្នុង Google: https://www.google.com",
                                          disable_web_page_preview=True)
    await u.effective_chat.send_action("typing")
    r = await ai(q)
    body = r or "🤖 មិនមានការតភ្ជាប់ AI ទេ សូមប្រើតំណ Google ខាងក្រោម។"
    await u.message.reply_text(f"💬 {body}\n\n🌐 ស្វែងរកបន្ថែមក្នុង Google: {g}", disable_web_page_preview=True)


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
    ft = fuel_text()
    if ft:
        parts.append("\n" + ft)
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
    print(f"[daily] sending to {len(ids)} chat(s)")
    for cid in ids:
        try:
            await ctx.bot.send_message(int(cid), await build_daily(cid))
        except Exception as e:
            print(f"[daily] failed for {cid}: {e!r}")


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
async def fixtures(u, c):
    await u.message.reply_text(
        "⚽ ការប្រកួត និងលទ្ធផលកីឡា\n\n"
        "🔗 Soccerway: https://www.soccerway.com/\n"
        "🔗 Thscore: https://www.thscore.com/\n"
        "🔗 NowGoal: https://www.nowgoal.com/",
        disable_web_page_preview=True)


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
    lines = ["🗓 ប្រតិទិនខ្មែរ (គ្រិស្តសករាជ & ពុទ្ធសករាជ)", "", kh_date_text(d),
             f"🌙 ចន្ទគតិ (ប្រហាក់ប្រហែល): {moon}"]
    nxt = dt.date(d.year, 4, 13)
    if nxt < d:
        nxt = dt.date(d.year + 1, 4, 13)
    left = (nxt - d).days
    lines.append("")
    lines.append("🎊 ថ្ងៃចូលឆ្នាំខ្មែរ!" if left == 0 else
                 f"🎊 នៅសល់ {kh_num(left)} ថ្ងៃទៀតដល់ថ្ងៃចូលឆ្នាំខ្មែរ (១៣ មេសា)")
    lines.append("\n⚠️ ចន្ទគតិគណនាតាមវដ្តព្រះចន្ទ អាចខុសពីប្រតិទិនផ្លូវការ ១ ថ្ងៃ")
    await u.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- [12] Khmer food
async def food_cmd(u, c):
    raw = args_text(c)
    if not raw:
        lines = ["🍲 ម្ហូបខ្មែរ 50 មុខ",
                 "វាយ /food <លេខ> ឬ /food <ឈ្មោះ> ឬ /food random", ""]
        lines += [f"{i + 1}. {f['name']}" for i, f in enumerate(FOODS)]
        return await u.message.reply_text("\n".join(lines))
    if raw.lower() == "random":
        f = random.choice(FOODS)
    elif raw.isdigit() and 1 <= int(raw) <= len(FOODS):
        f = FOODS[int(raw) - 1]
    else:
        match = [x for x in FOODS if raw in x["name"]]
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
HEALTH_NOTE = "⚠️ ព័ត៌មានទូទៅ មិនជំនួសការពិគ្រោះវេជ្ជបណ្ឌិតទេ"
EXERCISE_TIPS = [
    "🚶 ដើរលឿន 30 នាទី រាល់ថ្ងៃ ជួយបេះដូង និងសម្ពាធឈាម",
    "🧘 លាតសន្ធឹងសាច់ដុំ 5–10 នាទី មុន និងក្រោយការហាត់",
    "🏋️ ហាត់ទម្ងន់ខ្លួនឯង (Push-up, Squat) 2–3 ដងក្នុងមួយសប្តាហ៍",
    "🚴 ជិះកង់ ឬហែលទឹក ជាកីឡាដែលស្រាលសម្រាប់សន្លាក់",
    "😴 គេងឱ្យបាន 7–8 ម៉ោងក្នុងមួយយប់ ជួយការងើបសាច់ដុំ",
    "💧 ផឹកទឹកឱ្យគ្រប់គ្រាន់ ជាពិសេសពេលហាត់",
    "📈 បង្កើនកម្រិតហាត់បន្តិចម្តងៗ កុំធ្វើច្រើនពេកភ្លាមៗ",
    "🤸 ហាត់ភាពបត់បែន (Yoga, លាតសន្ធឹង) ជាប្រចាំ",
]
DIET_TIPS = [
    "🥬 បរិភោគបន្លែ និងផ្លែឈើជាច្រើនប្រភេទ រាល់ថ្ងៃ",
    "🐟 ជ្រើសប្រភពប្រូតេអ៊ីនដូចជាត្រី ស៊ុត សណ្តែក ជាជាងសាច់ក្រហម",
    "🍚 ជ្រើសអង្ករត្រកូលបំពេញ (ឬអង្ករ/ធញ្ញជាតិពេញ) ជំនួសអង្ករសធ្លាយ",
    "🥛 ជ្រើសទឹកដោះគោ ឬ ទឹកដោះគោដែលគ្មានខ្លាញ់ ក្នុងកម្រិតសមរម្យ",
    "🧂 កាត់បន្ថយអំបិល ស្ករ និងអាហារចៀនឆ្អិន",
    "🥣 បរិភោគអាហារឱ្យបានទៀងទាត់ កុំដោះស្រាយដោយការអត់ឃ្លានយូរ",
    "💧 ផឹកទឹកជាទៀងទាត់ ជាជាងភេសជ្ជៈផ្អែម",
    "🍽 បែងចែកចានឱ្យមានបន្លែ ប្រូតេអ៊ីន និងកាបូអ៊ីដ្រាតគ្រប់គ្រាន់",
]
HEALTHY_KH_FOODS = ["ត្រីស្ទឹង និងត្រីដែលអាំង ឬ អាំងឆ្អិន", "បន្លែស្លឹកដូចជា ស្ពៃ ត្រកួន ម្រះ",
                    "ស៊ុប ម្ជូរ និងសម្លឆ្អិនដោយមិនប្រើខ្លាញ់ច្រើន", "សណ្តែក និងដំឡូងជ្វា ដំឡូងកែវ",
                    "ផ្លែឈើស្រស់ដូចជា ល្វា ស្វាយ ចេកឆ្អិន"]


async def health_menu(u, c):
    await u.message.reply_text(
        "🩺 ការថែទាំសុខភាព\n"
        "/exercise – គន្លឹះលំហាត់ប្រាណ\n"
        "/diet – គន្លឹះរបបអាហារ\n"
        "/bmr ភេទ អាយុ កម្ពស់(cm) ទម្ងន់(kg) – គណនា BMR\n"
        "  ឧ. /bmr ប្រុស 25 170 65\n\n" + HEALTH_NOTE)


async def exercise(u, c):
    tips = random.sample(EXERCISE_TIPS, 4)
    await u.message.reply_text("🏃 គន្លឹះលំហាត់ប្រាណ\n\n" + "\n".join(tips) + "\n\n" + HEALTH_NOTE)


async def diet(u, c):
    await u.message.reply_text("🥗 គន្លឹះរបបអាហារ\n\n" + "\n".join(DIET_TIPS)
                               + "\n\n🍲 ម្ហូបសុខភាពខ្មែរ៖\n" + "\n".join(f"• {x}" for x in HEALTHY_KH_FOODS)
                               + "\n\n" + HEALTH_NOTE)


async def bmr(u, c):
    if u.effective_chat.type != "private":
        return await u.message.reply_text("🔒 សូមប្រើ /bmr ក្នុងការជជែកផ្ទាល់ជាមួយខ្ញុំ (private) ដើម្បីការពារព័ត៌មានផ្ទាល់ខ្លួន")
    if len(c.args) != 4:
        return await u.message.reply_text("ប្រើ៖ /bmr ភេទ អាយុ កម្ពស់(cm) ទម្ងន់(kg)\nឧ. /bmr ប្រុស 25 170 65")
    sex, age, h, w = c.args[0].lower(), c.args[1], c.args[2], c.args[3]
    if sex in ("ប្រុស", "m", "male"):
        male = True
    elif sex in ("ស្រី", "f", "female"):
        male = False
    else:
        return await u.message.reply_text("ភេទត្រូវជា ប្រុស ឬ ស្រី")
    try:
        age, h, w = int(age), float(h), float(w)
    except ValueError:
        return await u.message.reply_text("អាយុ កម្ពស់ និងទម្ងន់ត្រូវជាលេខ")
    if not (10 <= age <= 100 and 100 <= h <= 250 and 30 <= w <= 300):
        return await u.message.reply_text("តម្លៃមិនស្ថិតក្នុងជួរសមស្រប (អាយុ 10–100, កម្ពស់ 100–250, ទម្ងន់ 30–300)")
    val = 10 * w + 6.25 * h - 5 * age + (5 if male else -161)
    await u.message.reply_text(
        f"🔥 BMR (កាឡូរីដែលរាងកាយប្រើពេលសម្រាក): ~{val:,.0f} kcal/ថ្ងៃ\n"
        "(គណនាតាមរូបមន្ត Mifflin-St Jeor)\n\n" + HEALTH_NOTE)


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
            print(f"[autodel] deleted {msg_id} in {chat_id}")
        except Exception as e:
            low = str(e).lower()
            if "not found" in low or "can't be deleted" in low:
                print(f"[autodel] already gone {msg_id} in {chat_id}: {e!r}")
            elif tries < 10:
                print(f"[autodel] retry {msg_id} in {chat_id} ({tries + 1}): {e!r}")
                keep.append([chat_id, msg_id, now + 60, tries + 1])
            else:
                print(f"[autodel] GIVE UP {msg_id} in {chat_id}: {e!r}")
    DATA["pending_del"] = keep
    save()


async def schedule_delete(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """សារសមាជិកក្នុងក្រុម លុបបន្ទាប់ពី 24 ម៉ោង"""
    if u.effective_message and u.effective_chat.type in ("group", "supergroup"):
        queue_delete(u.effective_chat.id, u.effective_message.message_id, MEMBER_DELETE_SECONDS)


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
             "", "⚠️ បើ Railway Restart សារដែលកំពុងរង់ចាំនឹងមិនត្រូវលុប"]
    await u.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- [15] fuel & horoscope
KH_ANIMALS = ["ជូត", "ឆ្លូវ", "ខាល", "ថោះ", "រោង", "ម្សាញ់", "មមី", "មមែ", "វក", "រកា", "ចចក", "កុរ"]


# ---------------------------------------------------------------- [15] fuel & horoscope
FUEL_KEYS = ["សាំងធម្មតា", "សាំងស៊ុបពែរ", "ម៉ាស៊ូត", "ហ្គាស"]
FUEL_ALIAS = {"សាំង": "សាំងធម្មតា", "ធម្មតា": "សាំងធម្មតា", "ស៊ុពារ": "សាំងស៊ុបពែរ",
              "ស៊ុបពែរ": "សាំងស៊ុបពែរ", "សាំងស៊ុពារ": "សាំងស៊ុបពែរ"}
FUEL_LABEL = {"សាំងធម្មតា": "⛽ សាំងធម្មតា", "សាំងស៊ុបពែរ": "🚀 សាំងស៊ុបពែរ",
              "ម៉ាស៊ូត": "🛢 ម៉ាស៊ូត", "ហ្គាស": "🔥 ហ្គាស (LPG)"}


def fuel_text():
    f = DATA.get("fuel")
    if not f:
        return None
    hist = DATA.get("fuel_hist", [])
    prev = hist[-2] if len(hist) >= 2 else None
    lines = ["⛽ តម្លៃប្រចាំថ្ងៃ (រៀល/លីត្រ)", f"📅 ថ្ងៃទី {f['date']}", ""]
    for k in FUEL_KEYS:
        if k not in f["prices"]:
            continue
        cur = f["prices"][k]
        line = f"• {FUEL_LABEL[k]}: {cur:,} ៛"
        if prev and k in prev["prices"]:
            diff = cur - prev["prices"][k]
            if diff > 0:
                line += f"  ▲ ឡើង {diff:,} ៛"
            elif diff < 0:
                line += f"  ▼ ចុះ {-diff:,} ៛"
            else:
                line += "  ➖ មិនប្រែប្រួល"
        lines.append(line)
    if prev:
        lines += ["", f"📊 ប្រៀបធៀបនឹងថ្ងៃទី {prev['date']}"]
    lines.append("⚠️ តម្លៃ admin បញ្ចូលតាមប្រកាសផ្លូវការ")
    return "\n".join(lines)


async def fuel_cmd(u, c):
    t = fuel_text()
    if not t:
        return await u.message.reply_text(
            "⛽ មិនទាន់មានតម្លៃទេ\n"
            "(admin: /setfuel សាំងធម្មតា 4500 សាំងស៊ុបពែរ 5000 ម៉ាស៊ូត 4800 ហ្គាស 4000)")
    await u.message.reply_text(t)


async def setfuel_cmd(u, c):
    if not await is_admin(u, c):
        return await u.message.reply_text("⛔ សម្រាប់ admin ប៉ុណ្ណោះ")
    args = list(c.args)
    prices = {}
    try:
        for i in range(0, len(args) - 1, 2):
            name = FUEL_ALIAS.get(args[i], args[i])
            if name in FUEL_KEYS:
                prices[name] = int(float(args[i + 1].replace(",", "")))
    except ValueError:
        prices = {}
    if not prices:
        return await u.message.reply_text(
            "ប្រើ៖ /setfuel សាំងធម្មតា 4500 សាំងស៊ុបពែរ 5000 ម៉ាស៊ូត 4800 ហ្គាស 4000")
    old = DATA.get("fuel", {}).get("prices", {})
    current = {FUEL_ALIAS.get(k, k): v for k, v in old.items()}
    current.update(prices)
    today = dt.datetime.now(TZ).strftime("%d-%m-%Y")
    entry = {"date": today, "prices": dict(current)}
    hist = DATA.setdefault("fuel_hist", [])
    if hist and hist[-1]["date"] == today:
        hist[-1] = entry
    else:
        hist.append(entry)
    del hist[:-30]
    DATA["fuel"] = entry
    save()
    await u.message.reply_text("✅ បានកែតម្លៃ\n\n" + fuel_text())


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


async def horoscope_cmd(u, c):
    usage = "ប្រើ៖ /horoscope ថ្ងៃ-ខែ-ឆ្នាំកំណើត\nឧទាហរណ៍: /horoscope 15-04-1995"
    try:
        b = dt.datetime.strptime(args_text(c).replace("/", "-"), "%d-%m-%Y").date()
    except ValueError:
        return await u.message.reply_text(usage)
    today = dt.datetime.now(TZ).timetuple().tm_yday
    sign = western_sign(b.month, b.day)
    animal = KH_ANIMALS[(b.year - 4) % 12]
    element = KH_ELEMENTS[b.year % 10]
    msg = HORO_MSGS[(today + b.day) % len(HORO_MSGS)]
    await u.message.reply_text(
        f"🔮 ហោរាសាស្ត្រ\n\n♈ រាសីតាមថ្ងៃកំណើត: {sign}\n"
        f"🐲 ឆ្នាំកំណើត: {animal} (ធាតុ{element})\n\n"
        f"✨ ការព្យាករណ៍ថ្ងៃនេះ:\n{msg}\n\n"
        "⚠️ ជាការកម្សាន្តប៉ុណ្ណោះ មិនមែនជាការសម្រេចចិត្តពិត")


HELP = "\n".join([
    "🤖 Koval Bot - បញ្ជី Command",
    "😄 ជជែក: /hello /joke /riddle /quote /roast /compliment /truth /dare /wouldyou /fact",
    "⚽ កីឡា: /sport /fixtures",
    "🍲 ម្ហូប: /food",
    "🩺 សុខភាព: /health /exercise /diet /bmr",
    "📰 ព័ត៌មាន: /news /tech /weather /exchange /gold /stock /crypto /today /holiday /trend",
    "⛽ តម្លៃ: /fuel /setfuel",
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
            if chat.get("type") in ("group", "supergroup") and result.get("message_id"):
                queue_delete(chat["id"], result["message_id"], BOT_DELETE_SECONDS)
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
    "stock": stock, "fixtures": fixtures, "calendar": calendar_cmd, "food": food_cmd, "forex": forex_cmd, "location": share_location_cmd, "chatid": chatid, "checkdel": checkdel, "fuel": fuel_cmd, "setfuel": setfuel_cmd, "horoscope": horoscope_cmd, "health": health_menu, "exercise": exercise, "diet": diet, "bmr": bmr,
}


def main():
    if not BOT_TOKEN:
        raise SystemExit("សូមកំណត់ BOT_TOKEN (export BOT_TOKEN=xxxx)")
    # protect_content=True ត្រូវបានអនុវត្តលើសារ bot ទាំងអស់ (reply, send_message, poll ...)
    # ដោយមិនចាំបាច់ដាក់ក្នុងគ្រប់ reply_text
    defaults = Defaults(tzinfo=TZ, protect_content=True)
    app = (Application.builder()
           .bot(AutoDeleteBot(token=BOT_TOKEN, defaults=defaults))
           .build())
    for name, fn in COMMANDS.items():
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_member))
    app.add_handler(MessageHandler(filters.LOCATION, on_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, schedule_delete), group=1)
    app.job_queue.run_daily(daily_job, dt.time(7, 0, tzinfo=TZ))
    app.job_queue.run_repeating(sweep_deletes, interval=30, first=15)
    print("Koval bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()

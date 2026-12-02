# ============================================================
# KHALE × MOBIN — Telegram Bot + HTML5 Game launcher
# Python 3.10+ | python-telegram-bot 22.x | Pydroid 3
# ============================================================

import random
import sqlite3
import time
import re
import hmac
import hashlib
import base64
import os
from pathlib import Path

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ======================= SETTINGS ============================

# All secrets and deployment settings are supplied by Liara Environment Variables.
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GAME_URL = os.getenv("GAME_URL", "").strip()
GAME_SHORT_NAME = os.getenv("GAME_SHORT_NAME", "KHALE").strip()
GAME_SIGNING_SECRET = os.getenv("GAME_SIGNING_SECRET", "").strip()

# Set ADMIN_USER_ID in Liara after obtaining your numeric Telegram ID with /myid.
ADMIN_USER_ID = int(os.getenv("ADMIN_USER_ID", "0"))
ADMIN_USERNAME_FALLBACK = os.getenv("ADMIN_USERNAME_FALLBACK", "creatour_god").strip()

# Liara's persistent disk is mounted at /data. Local runs use a file beside this script.
DB_NAME = os.getenv("DB_PATH", str(Path(__file__).with_name("mobin_final.db")))
Path(DB_NAME).parent.mkdir(parents=True, exist_ok=True)
KEYWORD_COOLDOWN = 5
SEX_COOLDOWN = 3600
ARENA_COOLDOWN = 3600

# ============================================================


def open_db():
    connection = sqlite3.connect(DB_NAME, check_same_thread=False, timeout=20)
    connection.row_factory = sqlite3.Row
    return connection


db = open_db()


# ======================= DATABASE ============================

def init_db():
    db.execute("""
        CREATE TABLE IF NOT EXISTS players (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            name TEXT,
            username TEXT,
            points REAL DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            xp INTEGER DEFAULT 0,
            PRIMARY KEY (chat_id, user_id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS cooldowns (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            last_time REAL,
            PRIMARY KEY (chat_id, user_id, action)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS duels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            challenger INTEGER,
            opponent INTEGER,
            stake REAL,
            status TEXT
        )
    """)

    # Migration for older databases.
    columns = [r["name"] for r in db.execute("PRAGMA table_info(players)").fetchall()]
    if "username" not in columns:
        db.execute("ALTER TABLE players ADD COLUMN username TEXT")
    if "xp" not in columns:
        db.execute("ALTER TABLE players ADD COLUMN xp INTEGER DEFAULT 0")
    if "wins" not in columns:
        db.execute("ALTER TABLE players ADD COLUMN wins INTEGER DEFAULT 0")
    if "losses" not in columns:
        db.execute("ALTER TABLE players ADD COLUMN losses INTEGER DEFAULT 0")

    db.commit()


def get_player(chat_id: int, user):
    db.execute("""
        INSERT OR IGNORE INTO players (chat_id, user_id, name, username)
        VALUES (?, ?, ?, ?)
    """, (chat_id, user.id, user.full_name, user.username))

    db.execute("""
        UPDATE players SET name = ?, username = ?
        WHERE chat_id = ? AND user_id = ?
    """, (user.full_name, user.username, chat_id, user.id))
    db.commit()

    return db.execute("""
        SELECT * FROM players WHERE chat_id = ? AND user_id = ?
    """, (chat_id, user.id)).fetchone()


def add_points(chat_id, user_id, amount):
    db.execute("""
        UPDATE players SET points = MAX(0, points + ?)
        WHERE chat_id = ? AND user_id = ?
    """, (amount, chat_id, user_id))
    db.commit()


def add_xp(chat_id, user_id, amount):
    db.execute("""
        UPDATE players SET xp = MIN(500, xp + ?)
        WHERE chat_id = ? AND user_id = ?
    """, (amount, chat_id, user_id))
    db.commit()


def level_of(xp):
    return min(5, (int(xp) // 100) + 1)


def reward_of(level):
    return 1 + (level - 1) * 0.5


def cooldown_left(chat_id, user_id, action, seconds):
    row = db.execute("""
        SELECT last_time FROM cooldowns
        WHERE chat_id = ? AND user_id = ? AND action = ?
    """, (chat_id, user_id, action)).fetchone()
    if not row:
        return 0
    return max(0, seconds - (time.time() - row["last_time"]))


def set_cooldown(chat_id, user_id, action):
    db.execute("""
        INSERT OR REPLACE INTO cooldowns VALUES (?, ?, ?, ?)
    """, (chat_id, user_id, action, time.time()))
    db.commit()


# ========================== ADMIN ===========================

def is_admin(user):
    if ADMIN_USER_ID:
        return user.id == ADMIN_USER_ID
    return bool(user.username and user.username.lower() == ADMIN_USERNAME_FALLBACK.lower())


async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        f"🆔 شناسه عددی تلگرام شما:\n{update.effective_user.id}\n\n"
        "این عدد را در ADMIN_USER_ID داخل bot.py قرار بده تا مدیریت فقط با شناسه خودت انجام شود."
    )


async def addpoints_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message
    chat_id = update.effective_chat.id

    if not is_admin(user):
        await message.reply_text("⛔ فقط مدیر ربات اجازه استفاده از این دستور را دارد.")
        return

    if not context.args:
        await message.reply_text(
            "روش استفاده:\n"
            "روی پیام فرد ریپلای کن و بنویس:\n/addpoints 100\n\n"
            "برای کم کردن امتیاز:\n/addpoints -50\n\n"
            "یا با نام کاربری:\n/addpoints @username 100"
        )
        return

    target = None
    amount = None

    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
        try:
            amount = float(context.args[0])
        except ValueError:
            await message.reply_text("❌ مقدار امتیاز باید عدد باشد.")
            return
    elif len(context.args) >= 2:
        username = context.args[0].lstrip("@").lower()
        try:
            amount = float(context.args[1])
        except ValueError:
            await message.reply_text("❌ مقدار امتیاز نامعتبر است.")
            return

        row = db.execute("""
            SELECT user_id, name, username FROM players
            WHERE chat_id = ? AND LOWER(username) = ?
        """, (chat_id, username)).fetchone()
        if not row:
            await message.reply_text(
                "❌ این کاربر در دیتابیس این گروه پیدا نشد.\n"
                "ابتدا باید در همین گروه با ربات تعامل کرده باشد."
            )
            return
        add_points(chat_id, row["user_id"], amount)
        updated = db.execute("""
            SELECT points FROM players WHERE chat_id = ? AND user_id = ?
        """, (chat_id, row["user_id"])).fetchone()
        await message.reply_text(
            f"✅ امتیاز تغییر کرد.\n👤 {row['name']}\n"
            f"💰 تغییر: {amount:+g}\n🏆 امتیاز جدید: {updated['points']:g}"
        )
        return
    else:
        await message.reply_text("❌ روی پیام بازیکن ریپلای کن یا @username و مقدار را بنویس.")
        return

    if target.is_bot:
        await message.reply_text("❌ نمی‌توان به ربات امتیاز داد.")
        return
    if amount == 0 or abs(amount) > 1_000_000:
        await message.reply_text("❌ مقدار امتیاز نامعتبر است.")
        return

    get_player(chat_id, target)
    add_points(chat_id, target.id, amount)
    updated = get_player(chat_id, target)
    await message.reply_text(
        f"✅ امتیاز با موفقیت تغییر کرد!\n\n"
        f"👤 بازیکن: {target.full_name}\n"
        f"💰 تغییر: {amount:+g}\n"
        f"🏆 امتیاز جدید: {updated['points']:g}"
    )


# =========================== MENU ===========================

def main_keyboard():
    # This button sends a real Telegram Game message; the Play button on that
    # Game message is the one that launches the HTML5 page and records scores.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎮 ورود به بازی KHALE", callback_data="open_game")],
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top"),
        ],
        [
            InlineKeyboardButton("⚔️ راهنمای دوئل", callback_data="duel_help"),
            InlineKeyboardButton("🎁 آرنا", callback_data="arena"),
        ],
        [
            InlineKeyboardButton("📊 آمار", callback_data="stats"),
            InlineKeyboardButton("📜 قوانین", callback_data="rules"),
        ],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    get_player(update.effective_chat.id, user)
    await update.effective_message.reply_text(
        f"سلام {user.first_name} 😎\n\n"
        "به بازی مبین × خاله خوش اومدی!\n"
        "برای ورود به بازی روی دکمه اول بزن یا /game را ارسال کن.",
        reply_markup=main_keyboard(),
    )


async def game_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send the official Telegram Game card with its Play button."""
    await context.bot.send_game(
        chat_id=update.effective_chat.id,
        game_short_name=GAME_SHORT_NAME,
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "📚 دستورات بازی:\n\n"
        "/start — منوی اصلی\n"
        "/game — ارسال کارت رسمی بازی KHALE\n"
        "/profile — پروفایل\n"
        "/top — جدول برترین‌ها\n"
        "/duel مقدار — دعوت به دوئل (با ریپلای)\n"
        "/arena — بازی آرنا\n"
        "/sex — مینی‌گیم شانسی\n"
        "/stats — آمار گروه\n"
        "/rules — قوانین\n"
        "/myid — نمایش شناسه عددی خودت\n\n"
        "مدیر: با ریپلای روی پیام فرد، دستور /addpoints 100 را اجرا کن."
    )


# ========================== PROFILE =========================
async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    player = get_player(update.effective_chat.id, update.effective_user)
    level = level_of(player["xp"])
    await update.effective_message.reply_text(
        f"👤 پروفایل {player['name']}\n\n"
        f"🏆 امتیاز: {player['points']:g}\n"
        f"⭐ سطح: {level}/5\n"
        f"✨ XP: {player['xp']}/500\n"
        f"⚔️ برد: {player['wins']}\n"
        f"💀 باخت: {player['losses']}\n"
        f"🎯 امتیاز هر کلمه: {reward_of(level):g}"
    )


async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    rows = db.execute("""
        SELECT name, points FROM players WHERE chat_id = ?
        ORDER BY points DESC LIMIT 10
    """, (chat_id,)).fetchall()
    if not rows:
        await update.effective_message.reply_text("هنوز بازیکنی ثبت نشده است.")
        return
    result = "🏆 برترین بازیکنان گروه:\n\n"
    for i, row in enumerate(rows, 1):
        result += f"{i}. {row['name']} — {row['points']:g} امتیاز\n"
    await update.effective_message.reply_text(result)


# ============================ DUEL ==========================
def duel_power(points, xp):
    level = level_of(xp)
    random_power = random.uniform(0, 100)
    score_bonus = 2.2 * (max(0, points) ** 0.5)
    level_bonus = 7 * (level - 1)
    return random_power + score_bonus + level_bonus


async def duel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user
    chat_id = update.effective_chat.id

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply_text("برای دعوت به دوئل، روی پیام حریف ریپلای کن.")
        return

    opponent = message.reply_to_message.from_user
    if opponent.is_bot or opponent.id == user.id:
        await message.reply_text("❌ این بازیکن قابل انتخاب نیست.")
        return

    try:
        stake = float(context.args[0])
    except (IndexError, ValueError):
        await message.reply_text("روش استفاده: /duel 20")
        return
    if stake <= 0 or stake > 100_000:
        await message.reply_text("❌ مبلغ شرط نامعتبر است.")
        return

    player = get_player(chat_id, user)
    get_player(chat_id, opponent)
    if player["points"] < stake:
        await message.reply_text("❌ امتیاز کافی برای شرط نداری.")
        return

    pending = db.execute("""
        SELECT id FROM duels WHERE chat_id = ? AND status = 'pending'
        AND (challenger = ? OR opponent = ?)
    """, (chat_id, user.id, user.id)).fetchone()
    if pending:
        await message.reply_text("❌ یک دوئل فعال داری.")
        return

    add_points(chat_id, user.id, -stake)
    cur = db.execute("""
        INSERT INTO duels (chat_id, challenger, opponent, stake, status)
        VALUES (?, ?, ?, ?, 'pending')
    """, (chat_id, user.id, opponent.id, stake))
    db.commit()
    duel_id = cur.lastrowid

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ قبول دوئل", callback_data=f"duel_yes:{duel_id}"),
        InlineKeyboardButton("❌ رد کردن", callback_data=f"duel_no:{duel_id}"),
    ]])
    await message.reply_text(
        f"⚔️ دعوت به دوئل!\n\n"
        f"👤 دعوت‌کننده: {user.full_name}\n"
        f"🎯 حریف: {opponent.full_name}\n"
        f"💰 شرط: {stake:g} امتیاز",
        reply_markup=keyboard,
    )


# ============================ ARENA =========================
ARENA_PRIZES = {
    "0": [-20, -10, 0, 5, 10, 20],
    "1": [-10, 0, 10, 20, 30, 50],
    "2": [0, 10, 20, 30, 50, 100],
}


def arena_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📦 جعبه اول", callback_data="box:0"),
        InlineKeyboardButton("🎁 جعبه دوم", callback_data="box:1"),
        InlineKeyboardButton("💎 جعبه سوم", callback_data="box:2"),
    ]])


async def arena_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    player = get_player(update.effective_chat.id, update.effective_user)
    if player["points"] < 500:
        await update.effective_message.reply_text(
            f"🔒 آرنا از ۵۰۰ امتیاز باز می‌شود.\nامتیاز فعلی: {player['points']:g}"
        )
        return
    await update.effective_message.reply_text("🎁 یکی از جعبه‌ها را انتخاب کن!", reply_markup=arena_keyboard())


# ======================== RANDOM MINI GAME ==================
async def sex_game(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id
    get_player(chat_id, user)
    remaining = cooldown_left(chat_id, user.id, "sex", SEX_COOLDOWN)
    if remaining > 0:
        await update.effective_message.reply_text(f"⏳ {int(remaining // 60) + 1} دقیقه دیگر امتحان کن.")
        return
    set_cooldown(chat_id, user.id, "sex")
    add_points(chat_id, user.id, 10)
    add_xp(chat_id, user.id, 10)
    await update.effective_message.reply_text(
        "🎮 مینی‌گیم شانسی!\n🎉 برنده شدی!\n💰 +10 امتیاز\n✨ +10 XP"
    )


# ========================= STATS & RULES ====================
async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    row = db.execute("""
        SELECT COUNT(*) AS players, SUM(points) AS points, SUM(wins) AS wins
        FROM players WHERE chat_id = ?
    """, (update.effective_chat.id,)).fetchone()
    await update.effective_message.reply_text(
        f"📊 آمار گروه\n\n"
        f"👥 بازیکنان: {row['players'] or 0}\n"
        f"🏆 مجموع امتیازها: {row['points'] or 0:g}\n"
        f"⚔️ مجموع بردها: {row['wins'] or 0}"
    )


async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "📜 قوانین بازی\n\n"
        "1. با گفتن «مبین» یا «خاله» امتیاز می‌گیری.\n"
        "2. هر سطح، امتیاز کلمات را افزایش می‌دهد.\n"
        "3. حداکثر سطح بازی ۵ است.\n"
        "4. از ۵۰۰ امتیاز، آرنا باز می‌شود.\n"
        "5. دوئل با شرط امتیازی انجام می‌شود.\n"
        "6. بازی KHALE از دکمه 🎮 در منوی اصلی اجرا می‌شود."
    )


# ============================ CALLBACKS ====================
def make_launch_token(user_id: int, chat_id: int, message_id: int) -> str:
    """Create a short-lived signed token; the browser never receives the bot token."""
    expires = int(time.time()) + 7200
    payload = f"{user_id}.{chat_id}.{message_id}.{expires}"
    signature = hmac.new(
        GAME_SIGNING_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    raw = f"{payload}.{signature}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


async def game_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Telegram sends game_short_name when the user taps the Play button."""
    query = update.callback_query
    if not query:
        return

    if query.game_short_name != GAME_SHORT_NAME:
        await query.answer(text="این بازی شناخته نشد.", show_alert=True)
        return

    if "YOUR-SERVICE" in GAME_URL or not GAME_URL.startswith("https://"):
        await query.answer(
            text="آدرس HTTPS سرور بازی هنوز در bot.py تنظیم نشده است.",
            show_alert=True,
        )
        return
    if "REPLACE_WITH_A_RANDOM_SECRET" in GAME_SIGNING_SECRET or len(GAME_SIGNING_SECRET) < 32:
        await query.answer(
            text="کلید امن بازی هنوز در bot.py تنظیم نشده است.",
            show_alert=True,
        )
        return
    if not query.message:
        await query.answer(text="این بازی باید از یک پیام معمولی ربات اجرا شود.", show_alert=True)
        return

    token = make_launch_token(
        query.from_user.id,
        query.message.chat_id,
        query.message.message_id,
    )
    separator = "&" if "?" in GAME_URL else "?"
    launch_url = f"{GAME_URL}{separator}launch={token}"
    await query.answer(url=launch_url)


async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    if not query.message:
        return
    chat_id = query.message.chat_id
    data = query.data or ""
    get_player(chat_id, user)

    if data == "open_game":
        await context.bot.send_game(chat_id=chat_id, game_short_name=GAME_SHORT_NAME)

    elif data == "profile":
        player = get_player(chat_id, user)
        await query.message.reply_text(
            f"👤 {player['name']}\n🏆 امتیاز: {player['points']:g}\n"
            f"⭐ سطح: {level_of(player['xp'])}/5\n✨ XP: {player['xp']}/500"
        )

    elif data == "top":
        rows = db.execute("""
            SELECT name, points FROM players WHERE chat_id = ?
            ORDER BY points DESC LIMIT 10
        """, (chat_id,)).fetchall()
        text = "🏆 برترین‌ها:\n\n"
        for i, row in enumerate(rows, 1):
            text += f"{i}. {row['name']} — {row['points']:g}\n"
        await query.message.reply_text(text if rows else "هنوز بازیکنی ثبت نشده است.")

    elif data == "duel_help":
        await query.message.reply_text("⚔️ برای دوئل، روی پیام حریف ریپلای کن و بنویس: /duel 20")

    elif data == "arena":
        player = get_player(chat_id, user)
        if player["points"] < 500:
            await query.message.reply_text("🔒 آرنا از ۵۰۰ امتیاز باز می‌شود.")
            return
        await query.message.reply_text("🎁 جعبه موردنظرت را انتخاب کن:", reply_markup=arena_keyboard())

    elif data == "stats":
        row = db.execute("""
            SELECT COUNT(*) AS players, SUM(points) AS points
            FROM players WHERE chat_id = ?
        """, (chat_id,)).fetchone()
        await query.message.reply_text(
            f"📊 بازیکنان: {row['players'] or 0}\n🏆 مجموع امتیاز: {row['points'] or 0:g}"
        )

    elif data == "rules":
        await query.message.reply_text(
            "📜 هر کلمه امتیاز دارد؛ سطح بالاتر یعنی پاداش بیشتر.\n"
            "آرنا از ۵۰۰ امتیاز باز می‌شود."
        )

    elif data.startswith("box:"):
        player = get_player(chat_id, user)
        if player["points"] < 500:
            await query.message.reply_text("❌ حداقل ۵۰۰ امتیاز لازم است.")
            return
        remaining = cooldown_left(chat_id, user.id, "arena", ARENA_COOLDOWN)
        if remaining > 0:
            await query.message.reply_text(f"⏳ {int(remaining // 60) + 1} دقیقه دیگر برگرد.")
            return
        box = data.split(":", 1)[1]
        if box not in ARENA_PRIZES:
            return
        prize = random.choice(ARENA_PRIZES[box])
        set_cooldown(chat_id, user.id, "arena")
        add_points(chat_id, user.id, prize)
        await query.message.reply_text(f"🎁 جعبه باز شد!\n💰 نتیجه: {prize:+g} امتیاز")

    elif data.startswith("duel_yes:"):
        try:
            duel_id = int(data.split(":", 1)[1])
        except ValueError:
            return
        duel = db.execute("""
            SELECT * FROM duels WHERE id = ? AND chat_id = ? AND status = 'pending'
        """, (duel_id, chat_id)).fetchone()
        if not duel:
            await query.message.reply_text("این دوئل دیگر فعال نیست.")
            return
        if user.id != duel["opponent"]:
            await query.message.reply_text("❌ این دعوت برای شما نیست.")
            return

        opponent_row = get_player(chat_id, user)
        if opponent_row["points"] < duel["stake"]:
            add_points(chat_id, duel["challenger"], duel["stake"])
            db.execute("UPDATE duels SET status = 'cancelled' WHERE id = ?", (duel_id,))
            db.commit()
            await query.message.reply_text("❌ امتیاز کافی نداری؛ دوئل لغو شد و شرط برگشت.")
            return

        challenger_row = db.execute("""
            SELECT * FROM players WHERE chat_id = ? AND user_id = ?
        """, (chat_id, duel["challenger"])).fetchone()
        if not challenger_row:
            await query.message.reply_text("❌ اطلاعات دعوت‌کننده پیدا نشد.")
            return

        add_points(chat_id, user.id, -duel["stake"])
        # Refresh the challenger after their stake was reserved earlier.
        challenger_row = db.execute("""
            SELECT * FROM players WHERE chat_id = ? AND user_id = ?
        """, (chat_id, duel["challenger"])).fetchone()
        opponent_row = get_player(chat_id, user)

        power1 = duel_power(challenger_row["points"], challenger_row["xp"])
        power2 = duel_power(opponent_row["points"], opponent_row["xp"])
        winner, loser = (duel["challenger"], duel["opponent"]) if power1 >= power2 else (duel["opponent"], duel["challenger"])

        add_points(chat_id, winner, duel["stake"] * 2)
        add_xp(chat_id, winner, 25)
        add_xp(chat_id, loser, 10)
        db.execute("UPDATE players SET wins = wins + 1 WHERE chat_id = ? AND user_id = ?", (chat_id, winner))
        db.execute("UPDATE players SET losses = losses + 1 WHERE chat_id = ? AND user_id = ?", (chat_id, loser))
        db.execute("UPDATE duels SET status = 'finished' WHERE id = ?", (duel_id,))
        db.commit()

        winner_row = db.execute("""
            SELECT name FROM players WHERE chat_id = ? AND user_id = ?
        """, (chat_id, winner)).fetchone()
        await query.message.reply_text(
            f"⚔️ دوئل به پایان رسید!\n\n👑 برنده: {winner_row['name']}\n"
            f"💰 جایزه: {duel['stake'] * 2:g} امتیاز\n✨ XP برنده: +25"
        )

    elif data.startswith("duel_no:"):
        try:
            duel_id = int(data.split(":", 1)[1])
        except ValueError:
            return
        duel = db.execute("""
            SELECT * FROM duels WHERE id = ? AND chat_id = ? AND status = 'pending'
        """, (duel_id, chat_id)).fetchone()
        if not duel:
            await query.message.reply_text("این دوئل دیگر فعال نیست.")
            return
        if user.id != duel["opponent"]:
            await query.message.reply_text("❌ این دعوت برای شما نیست.")
            return
        add_points(chat_id, duel["challenger"], duel["stake"])
        db.execute("UPDATE duels SET status = 'rejected' WHERE id = ?", (duel_id,))
        db.commit()
        await query.message.reply_text("❌ دوئل رد شد؛ امتیاز شرط برگشت داده شد.")


# ======================= GROUP MESSAGES ====================
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user
    if not message or not user or user.is_bot:
        return

    text = message.text or ""
    chat_id = update.effective_chat.id

    if user.username and user.username.lower() == ADMIN_USERNAME_FALLBACK.lower():
        if "محمدرضا" in text:
            await message.reply_text("👑 ارباب محمدرضا شیخ الاسلامی")
            return

    get_player(chat_id, user)
    count = text.count("مبین") + text.count("خاله")
    if count <= 0:
        return

    remaining = cooldown_left(chat_id, user.id, "keyword", KEYWORD_COOLDOWN)
    if remaining > 0:
        return

    player = get_player(chat_id, user)
    reward = reward_of(level_of(player["xp"]))
    add_points(chat_id, user.id, reward * count)
    add_xp(chat_id, user.id, count * 5)
    set_cooldown(chat_id, user.id, "keyword")

    if "مبین" in text:
        await message.reply_text("خاله 😂")
    elif "خاله" in text:
        await message.reply_text("مبین 😎")


# ============================ WELCOME ======================
async def welcome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    for member in update.effective_message.new_chat_members:
        if member.is_bot:
            continue
        get_player(update.effective_chat.id, member)
        await update.effective_message.reply_text(
            f"🎉 خوش اومدی {member.first_name}!\nبرای شروع بازی /start رو بزن."
        )


# ============================= MAIN ========================
def main():
    if not BOT_TOKEN:
        raise SystemExit("متغیر محیطی BOT_TOKEN در Liara تنظیم نشده است.")
    if not GAME_URL.startswith("https://"):
        raise SystemExit("متغیر GAME_URL باید یک آدرس HTTPS معتبر باشد.")
    if len(GAME_SIGNING_SECRET) < 32:
        raise SystemExit("متغیر GAME_SIGNING_SECRET باید حداقل ۳۲ کاراکتر باشد.")

    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("myid", myid_command))
    app.add_handler(CommandHandler("game", game_command))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("top", top_command))
    app.add_handler(CommandHandler("addpoints", addpoints_command))
    app.add_handler(CommandHandler("duel", duel_command))
    app.add_handler(CommandHandler("arena", arena_command))
    app.add_handler(CommandHandler("sex", sex_game))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("rules", rules_command))

    # Game callbacks must be handled separately from normal callback_data.
    app.add_handler(CallbackQueryHandler(game_callback, game_pattern=f"^{re.escape(GAME_SHORT_NAME)}$"))
    app.add_handler(CallbackQueryHandler(
        callbacks,
        pattern=r"^(open_game|profile|top|duel_help|arena|stats|rules|box:[0-2]|duel_yes:\d+|duel_no:\d+)$",
    ))

    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    print("KHALE × MOBIN BOT IS RUNNING...")
    print("برای توقف ربات Ctrl+C را بزن.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

import os
import sqlite3
import random
import time
import html
import threading
from telebot import TeleBot, types
from telebot.apihelper import ApiTelegramException
from datetime import datetime, timedelta

# --- НАСТРОЙКИ БОТА ---
TOKEN = "8698184984:AAELNwDrAp9uPpxRbYoqAMCv5onufVJoupI"
ADMIN_ID = 8363674343
ADMIN_ID_2 = 5341904332
BOT = TeleBot(TOKEN)
DB_NAME = "rpg_game_v3.db"

# --- ПУЛ СОЕДИНЕНИЙ ДЛЯ БД ---
import queue
DB_POOL = queue.Queue(maxsize=10)

def get_db_connection():
    try:
        return DB_POOL.get_nowait()
    except queue.Empty:
        conn = sqlite3.connect(DB_NAME, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

def return_db_connection(conn):
    try:
        DB_POOL.put_nowait(conn)
    except queue.Full:
        conn.close()

# Инициализация пула
for _ in range(5):
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    DB_POOL.put(conn)

# --- КЭШ ДЛЯ ПОЛЬЗОВАТЕЛЕЙ ---
USER_CACHE = {}
CACHE_TTL = 30

def get_cached_user(user_id):
    if user_id in USER_CACHE:
        data, timestamp = USER_CACHE[user_id]
        if time.time() - timestamp < CACHE_TTL:
            return data.copy()
    return None

def set_cached_user(user_id, data):
    USER_CACHE[user_id] = (data.copy(), time.time())

def clear_user_cache(user_id):
    if user_id in USER_CACHE:
        del USER_CACHE[user_id]

# --- ИНИЦИАЛИЗАЦИЯ БАЗЫ ДАННЫХ ---
def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            gold INTEGER DEFAULT 500,
            exp INTEGER DEFAULT 0,
            trophies INTEGER DEFAULT 0,
            last_boss TEXT DEFAULT '0',
            pass_exp INTEGER DEFAULT 0,
            pass_lvl INTEGER DEFAULT 1,
            slots_unlocked INTEGER DEFAULT 3,
            mult_gold_lvl INTEGER DEFAULT 0,
            mult_atk_lvl INTEGER DEFAULT 0,
            endless_waves INTEGER DEFAULT 0
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            card_name TEXT,
            rarity TEXT,
            level INTEGER DEFAULT 1,
            hp INTEGER,
            atk INTEGER,
            is_equipped INTEGER DEFAULT 0,
            variant TEXT DEFAULT 'обычный'
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS leaderboard (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            trophies INTEGER DEFAULT 0,
            week_start TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS endless_leaderboard (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            waves INTEGER DEFAULT 0,
            week_start TEXT
        )
    ''')
    
    # Миграции
    try: cursor.execute("ALTER TABLE users ADD COLUMN pass_exp INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE users ADD COLUMN pass_lvl INTEGER DEFAULT 1")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE users ADD COLUMN slots_unlocked INTEGER DEFAULT 3")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE users ADD COLUMN mult_gold_lvl INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE users ADD COLUMN mult_atk_lvl INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE inventory ADD COLUMN variant TEXT DEFAULT 'обычный'")
    except sqlite3.OperationalError: pass
    try: cursor.execute("ALTER TABLE users ADD COLUMN endless_waves INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
        
    conn.commit()
    return_db_connection(conn)

def get_setting(key, default):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    return_db_connection(conn)
    if row:
        return row[0]
    return default

def set_setting(key, value):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    return_db_connection(conn)

def notify_all_players(text):
    """Отправка уведомления всем игрокам"""
    def send_notifications():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM users")
        users = cursor.fetchall()
        return_db_connection(conn)
        for u in users:
            try:
                BOT.send_message(u[0], text, parse_mode="Markdown")
                time.sleep(0.05)
            except Exception:
                pass
    
    threading.Thread(target=send_notifications, daemon=True).start()

# --- СИСТЕМА ШАНСОВ ---
RARITIES = {
    "Обычная": {"chance": 0.817},
    "Необычная": {"chance": 0.083},
    "Редкая": {"chance": 0.050},
    "Эпическая": {"chance": 0.026},
    "Мифическая": {"chance": 0.013},
    "Легендарная": {"chance": 0.006},
    "Секретная": {"chance": 0.002},
    "Божественная": {"chance": 0.0006},
    "Супер": {"chance": 0.0003}
}

# ЦВЕТА ДЛЯ РЕДКОСТЕЙ
RARITY_COLORS = {
    "Обычная": "⚪",
    "Необычная": "🟢",
    "Редкая": "🔵",
    "Эпическая": "🟣",
    "Мифическая": "🟡",
    "Легендарная": "🟠",
    "Секретная": "🔴",
    "Божественная": "💠",
    "Супер": "🌈",
    "УЛЬТРА": "💀",
    "Эксклюзив": "👑"
}

# --- РЕЕСТР ЮНИТОВ ---
UNIQUE_UNITS = {
    "Baby Cactus": {"rarity": "Эпическая", "hp": 400, "atk": 65},
    "Horden Melon": {"rarity": "Мифическая", "hp": 550, "atk": 105},
    "Glow Mushroom": {"rarity": "Легендарная", "hp": 900, "atk": 210},
    "Poisen Ivy": {"rarity": "Секретная", "hp": 1500, "atk": 340},
    "Ghost Pepper": {"rarity": "Супер", "hp": 6500, "atk": 1450},
    "Нейросеть": {"rarity": "Эпическая", "hp": 410, "atk": 68},
    "Кибер-Имплант": {"rarity": "Мифическая", "hp": 560, "atk": 108},
    "Ядро": {"rarity": "Легендарная", "hp": 920, "atk": 215},
    "Нано-Бот": {"rarity": "Секретная", "hp": 1550, "atk": 345},
    "Терминал": {"rarity": "Супер", "hp": 6700, "atk": 1500},
    "Код-Гравер": {"rarity": "Обычная", "hp": 100, "atk": 12},
    "Термо-Скраппер": {"rarity": "Обычная", "hp": 120, "atk": 14},
    "Импульсный Наводчик": {"rarity": "Обычная", "hp": 90, "atk": 16},
    "Био-Дрон": {"rarity": "Обычная", "hp": 80, "atk": 15},
    "Сплавщик-01": {"rarity": "Обычная", "hp": 110, "atk": 11},
    "Вектор-Оператор": {"rarity": "Необычная", "hp": 140, "atk": 22},
    "Сигнальный Сканер": {"rarity": "Необычная", "hp": 155, "atk": 24},
    "Пневмо-Рейдер": {"rarity": "Необычная", "hp": 145, "atk": 20},
    "Кинетик-Ассистент": {"rarity": "Необычная", "hp": 150, "atk": 26},
    "Коррозийный Агент": {"rarity": "Необычная", "hp": 190, "atk": 16},
    "Кибер-Катализатор": {"rarity": "Редкая", "hp": 210, "atk": 38},
    "Нейро-Линкер": {"rarity": "Редкая", "hp": 250, "atk": 30},
    "Эхо-Локатор": {"rarity": "Редкая", "hp": 220, "atk": 34},
    "Плазма-Сварщик": {"rarity": "Редкая", "hp": 260, "atk": 28},
    "Квантовый Сталкер": {"rarity": "Редкая", "hp": 230, "atk": 42},
    "Симулякр Архитектора": {"rarity": "Божественная", "hp": 3200, "atk": 750},
    "Первородный Нексус": {"rarity": "Божественная", "hp": 3100, "atk": 780},
    "Космический Левиафан": {"rarity": "Супер", "hp": 7200, "atk": 1600},
    "Цифровой Феникс": {"rarity": "Супер", "hp": 6800, "atk": 1550},
    "Квантовый Титаник": {"rarity": "Супер", "hp": 7500, "atk": 1700},
    "Кибер-Император": {"rarity": "Эксклюзив", "hp": 4500, "atk": 1100},
    "Властелин Бездны": {"rarity": "УЛЬТРА", "hp": 25000, "atk": 5000, "unique": "Яд - каждый 3-й удар x10"},
    "Цифровой Ярон": {"rarity": "Эксклюзив", "hp": 12000, "atk": 3200, "unique": "Абсолютный доминион - урон x5 против боссов"},
    "Теневой Апостол": {"rarity": "Супер", "hp": 8000, "atk": 1850}
}

UNITS_LIST = list(UNIQUE_UNITS.keys())
INDEX_UNITS = [u for u in UNITS_LIST if UNIQUE_UNITS[u]["rarity"] not in ["УЛЬТРА", "Эксклюзив"]]

# --- ВАРИАНТЫ ЮНИТОВ ---
UNIT_VARIANTS = {
    "обычный": {"mult": 1.0, "label": ""},
    "золотой": {"mult": 1.15, "label": "⭐ ЗОЛОТОЙ"},
    "алмазный": {"mult": 1.40, "label": "💎 АЛМАЗНЫЙ"}
}

def get_unit_variant():
    roll = random.random()
    if roll < 0.015:
        return "алмазный"
    elif roll < 0.115:
        return "золотой"
    else:
        return "обычный"

# --- ДАННЫЕ ОСОБЫХ ПАКОВ ---
GHOST_PEPPER_PACK = {
    "Baby Cactus": ("Эпическая", 58.8),
    "Horden Melon": ("Мифическая", 30.0),
    "Glow Mushroom": ("Легендарная", 10.0),
    "Poisen Ivy": ("Секретная", 1.0),
    "Ghost Pepper": ("Супер", 0.2)
}

CYBER_PACK = {
    "Нейросеть": ("Эпическая", 57.5),
    "Кибер-Имплант": ("Мифическая", 25.0),
    "Ядро": ("Легендарная", 12.5),
    "Нано-Бот": ("Секретная", 4.5),
    "Терминал": ("Супер", 0.5)
}

def roll_pack(pack_chances, luck=1.0):
    adjusted = {}
    total = 0.0
    for name, (rarity, chance) in pack_chances.items():
        adj_chance = chance
        if rarity != "Эпическая":
            adj_chance *= luck
        adjusted[name] = adj_chance
        total += adj_chance
        
    rand = random.uniform(0, total)
    cumulative = 0.0
    for name, adj_chance in adjusted.items():
        cumulative += adj_chance
        if rand <= cumulative:
            return name
    return list(pack_chances.keys())[0]

# --- НАСТРОЙКИ СЛОЖНОСТИ ДАНЖЕЙ ---
DIFFICULTIES = {
    "easy": {"name": "Легко", "mult": 0.5, "gold": (5, 15), "exp": 10, "enemies": 1},
    "normal": {"name": "Нормал", "mult": 1.0, "gold": (15, 30), "exp": 25, "enemies": 1},
    "hard": {"name": "Сложно", "mult": 1.6, "gold": (30, 60), "exp": 50, "enemies": 2},
    "nightmare": {"name": "Найтмар", "mult": 2.5, "gold": (70, 130), "exp": 110, "enemies": 2},
    "legendary": {"name": "Легендарная", "mult": 4.0, "gold": (180, 300), "exp": 300, "enemies": 2},
    "godly": {"name": "Божественная 🔥", "mult": 10.0, "gold": (600, 1350), "exp": 1000, "enemies": 3}
}

# --- СИСТЕМА ОПЫТА ДЛЯ ПАССА ---
def get_pass_exp_required(level):
    if level >= 20:
        return float('inf')
    return int(100 + (level - 1) * 152.63)

# --- НАГРАДЫ БОЕВОГО ПАССА ---
PASS_REWARDS = {
    1: {"type": "gold", "amount": 100, "name": "100 Золота"},
    2: {"type": "gold", "amount": 150, "name": "150 Золота"},
    3: {"type": "gold", "amount": 200, "name": "200 Золота"},
    4: {"type": "gold", "amount": 250, "name": "250 Золота"},
    5: {"type": "gold", "amount": 300, "name": "300 Золота"},
    6: {"type": "gold", "amount": 350, "name": "350 Золота"},
    7: {"type": "gold", "amount": 400, "name": "400 Золота"},
    8: {"type": "gold", "amount": 450, "name": "450 Золота"},
    9: {"type": "gold", "amount": 500, "name": "500 Золота"},
    10: {"type": "gold", "amount": 600, "name": "600 Золота"},
    11: {"type": "gold", "amount": 700, "name": "700 Золота"},
    12: {"type": "cyber_pack", "amount": 1, "name": "1x Кибер-Пак 💾"},
    13: {"type": "gold", "amount": 800, "name": "800 Золота"},
    14: {"type": "cyber_pack", "amount": 2, "name": "2x Кибер-Пак 💾"},
    15: {"type": "gold", "amount": 900, "name": "900 Золота"},
    16: {"type": "cyber_pack", "amount": 3, "name": "3x Кибер-Пак 💾"},
    17: {"type": "gold", "amount": 1000, "name": "1000 Золота"},
    18: {"type": "cyber_pack", "amount": 4, "name": "4x Кибер-Пак 💾"},
    19: {"type": "gold", "amount": 1200, "name": "1200 Золота"},
    20: {"type": "unit_rarity", "rarity": "Эксклюзив", "name": "ЭКСКЛЮЗИВНЫЙ ЮНИТ 👑 Кибер-Император"}
}

# --- ЛИДЕРБОРД ---
def init_leaderboard():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT user_id FROM users")
    all_users = cursor.fetchall()
    
    for user in all_users:
        user_id = user[0]
        cursor.execute("SELECT user_id FROM leaderboard WHERE user_id = ?", (user_id,))
        if not cursor.fetchone():
            cursor.execute("SELECT username, trophies FROM users WHERE user_id = ?", (user_id,))
            user_data = cursor.fetchone()
            if user_data:
                cursor.execute("INSERT OR IGNORE INTO leaderboard (user_id, username, trophies, week_start) VALUES (?, ?, ?, datetime('now'))",
                             (user_id, user_data[0], user_data[1]))
    
    cursor.execute("SELECT user_id, username, endless_waves FROM users WHERE endless_waves >= 25")
    endless_users = cursor.fetchall()
    
    for user in endless_users:
        user_id, username, waves = user[0], user[1], user[2]
        cursor.execute("SELECT user_id FROM endless_leaderboard WHERE user_id = ?", (user_id,))
        if cursor.fetchone():
            cursor.execute("UPDATE endless_leaderboard SET waves = MAX(waves, ?), username = ? WHERE user_id = ?",
                         (waves, username, user_id))
        else:
            cursor.execute("INSERT INTO endless_leaderboard (user_id, username, waves, week_start) VALUES (?, ?, ?, datetime('now'))",
                         (user_id, username, waves))
    
    conn.commit()
    return_db_connection(conn)

def reset_leaderboard():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT user_id, username, trophies FROM leaderboard ORDER BY trophies DESC LIMIT 3")
    winners = cursor.fetchall()
    
    rewards = {
        0: {"gold": 150000, "rarity": "Супер", "tier": "Алмазный"},
        1: {"gold": 100000, "rarity": "Супер", "tier": "Золотой"},
        2: {"gold": 50000, "rarity": "Супер", "tier": "Бронзовый"}
    }
    
    for idx, winner in enumerate(winners):
        if idx < 3:
            reward = rewards[idx]
            cursor.execute("UPDATE users SET gold = gold + ? WHERE user_id = ?", (reward["gold"], winner[0]))
            
            super_units = [name for name, u in UNIQUE_UNITS.items() if u["rarity"] == "Супер"]
            if super_units:
                unit_name = random.choice(super_units)
                unit_data = UNIQUE_UNITS[unit_name]
                variant = "алмазный" if idx == 0 else "золотой" if idx == 1 else "обычный"
                mult = UNIT_VARIANTS[variant]["mult"]
                hp = int(unit_data["hp"] * mult)
                atk = int(unit_data["atk"] * mult)
                cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                               (winner[0], unit_name, unit_data["rarity"], hp, atk, variant))
                
                try:
                    BOT.send_message(winner[0], 
                                   f"🏆 **ПОБЕДА В НЕДЕЛЬНОМ РЕЙТИНГЕ!**\n\n"
                                   f"🥇 Ваше место: #{idx+1}\n"
                                   f"💰 Награда: {reward['gold']} золота\n"
                                   f"🎴 Юнит: {unit_name} [{reward['tier']} Супер]",
                                   parse_mode="Markdown")
                except:
                    pass
    
    cursor.execute("SELECT user_id, username, waves FROM endless_leaderboard ORDER BY waves DESC LIMIT 3")
    endless_winners = cursor.fetchall()
    
    for idx, winner in enumerate(endless_winners):
        if idx < 3:
            reward = rewards[idx]
            cursor.execute("UPDATE users SET gold = gold + ? WHERE user_id = ?", (reward["gold"], winner[0]))
            
            super_units = [name for name, u in UNIQUE_UNITS.items() if u["rarity"] == "Супер"]
            if super_units:
                unit_name = random.choice(super_units)
                unit_data = UNIQUE_UNITS[unit_name]
                variant = "алмазный" if idx == 0 else "золотой" if idx == 1 else "обычный"
                mult = UNIT_VARIANTS[variant]["mult"]
                hp = int(unit_data["hp"] * mult)
                atk = int(unit_data["atk"] * mult)
                cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                               (winner[0], unit_name, unit_data["rarity"], hp, atk, variant))
                
                try:
                    BOT.send_message(winner[0], 
                                   f"🏆 **ПОБЕДА В БЕСКОНЕЧНОМ РЕЙТИНГЕ!**\n\n"
                                   f"🥇 Ваше место: #{idx+1}\n"
                                   f"💰 Награда: {reward['gold']} золота\n"
                                   f"🎴 Юнит: {unit_name} [{reward['tier']} Супер]\n"
                                   f"🌊 Волны: {winner[2]}",
                                   parse_mode="Markdown")
                except:
                    pass
    
    cursor.execute("DELETE FROM leaderboard")
    cursor.execute("DELETE FROM endless_leaderboard")
    
    cursor.execute("SELECT user_id, username, trophies FROM users")
    all_users = cursor.fetchall()
    for user in all_users:
        cursor.execute("INSERT INTO leaderboard (user_id, username, trophies, week_start) VALUES (?, ?, ?, datetime('now'))",
                     (user[0], user[1], user[2]))
    
    cursor.execute("SELECT user_id, username, endless_waves FROM users WHERE endless_waves >= 25")
    endless_users = cursor.fetchall()
    for user in endless_users:
        cursor.execute("INSERT INTO endless_leaderboard (user_id, username, waves, week_start) VALUES (?, ?, ?, datetime('now'))",
                     (user[0], user[1], user[2]))
    
    conn.commit()
    return_db_connection(conn)
    
    notify_all_players("🏆 **НЕДЕЛЬНЫЙ РЕЙТИНГ ОБНОВЛЕН!**\nНаграды выданы победителям! Удачи в новом сезоне! 🚀")

def get_week_time_left():
    now = datetime.now()
    days_until_monday = (7 - now.weekday()) % 7
    if days_until_monday == 0:
        days_until_monday = 7
    next_monday = now + timedelta(days=days_until_monday)
    next_monday = next_monday.replace(hour=0, minute=0, second=0, microsecond=0)
    
    diff = next_monday - now
    hours = diff.seconds // 3600
    minutes = (diff.seconds % 3600) // 60
    return f"{diff.days}д {hours}ч {minutes}м"

# --- ОПТИМИЗИРОВАННЫЕ СИСТЕМНЫЕ ФУНКЦИИ ---
def get_user(user_id, username="Игрок"):
    cached = get_cached_user(user_id)
    if cached:
        return cached
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    user = cursor.fetchone()
    
    if not user:
        cursor.execute("INSERT INTO users (user_id, username) VALUES (?, ?)", (user_id, username))
        cursor.execute("INSERT OR IGNORE INTO leaderboard (user_id, username, trophies, week_start) VALUES (?, ?, 0, datetime('now'))", 
                      (user_id, username))
        conn.commit()
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        user = cursor.fetchone()
    
    return_db_connection(conn)
    
    result = {
        "user_id": user[0], "username": user[1], "gold": user[2],
        "exp": user[3], "trophies": user[4], "last_boss": float(user[5] if user[5] else 0),
        "pass_exp": user[6] if len(user) > 6 else 0, 
        "pass_lvl": user[7] if len(user) > 7 else 1,
        "slots_unlocked": user[8] if len(user) > 8 else 3,
        "mult_gold_lvl": user[9] if len(user) > 9 else 0,
        "mult_atk_lvl": user[10] if len(user) > 10 else 0,
        "endless_waves": user[11] if len(user) > 11 else 0
    }
    
    set_cached_user(user_id, result)
    return result

def update_user_stats(user_id, gold=0, exp=0, trophies=0, last_boss=None, pass_exp=0, endless_waves=0):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
        UPDATE users 
        SET gold = MAX(0, gold + ?), 
            exp = exp + ?, 
            trophies = MAX(0, trophies + ?), 
            pass_exp = pass_exp + ?,
            endless_waves = MAX(endless_waves, ?)
        WHERE user_id = ?
    """, (gold, exp, trophies, pass_exp, endless_waves, user_id))
    
    if last_boss is not None:
        cursor.execute("UPDATE users SET last_boss = ? WHERE user_id = ?", (str(last_boss), user_id))
    
    cursor.execute("SELECT user_id FROM leaderboard WHERE user_id = ?", (user_id,))
    if cursor.fetchone():
        cursor.execute("UPDATE leaderboard SET trophies = MAX(0, trophies + ?), username = (SELECT username FROM users WHERE user_id = ?) WHERE user_id = ?", 
                      (trophies, user_id, user_id))
    else:
        cursor.execute("SELECT username, trophies FROM users WHERE user_id = ?", (user_id,))
        user_row = cursor.fetchone()
        if user_row:
            cursor.execute("INSERT INTO leaderboard (user_id, username, trophies, week_start) VALUES (?, ?, ?, datetime('now'))", 
                          (user_id, user_row[0], max(0, trophies)))
    
    if endless_waves >= 25:
        cursor.execute("SELECT user_id FROM endless_leaderboard WHERE user_id = ?", (user_id,))
        if cursor.fetchone():
            cursor.execute("UPDATE endless_leaderboard SET waves = MAX(waves, ?), username = (SELECT username FROM users WHERE user_id = ?) WHERE user_id = ?", 
                          (endless_waves, user_id, user_id))
        else:
            cursor.execute("SELECT username FROM users WHERE user_id = ?", (user_id,))
            user_row = cursor.fetchone()
            if user_row:
                cursor.execute("INSERT INTO endless_leaderboard (user_id, username, waves, week_start) VALUES (?, ?, ?, datetime('now'))", 
                              (user_id, user_row[0], endless_waves))
    
    cursor.execute("SELECT pass_lvl, pass_exp FROM users WHERE user_id = ?", (user_id,))
    u_pass = cursor.fetchone()
    if u_pass:
        c_lvl, c_exp = u_pass[0], u_pass[1]
        levels_gained = 0
        while c_lvl < 20:
            needed = get_pass_exp_required(c_lvl)
            if c_exp >= needed:
                c_exp -= needed
                c_lvl += 1
                levels_gained += 1
            else:
                break
        
        if levels_gained > 0:
            cursor.execute("UPDATE users SET pass_lvl = ?, pass_exp = ? WHERE user_id = ?", 
                         (c_lvl, c_exp, user_id))
            
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(user_id)
    
    if u_pass and levels_gained > 0:
        for lvl in range(c_lvl - levels_gained + 1, c_lvl + 1):
            give_pass_reward(user_id, lvl)

def give_pass_reward(user_id, lvl):
    reward = PASS_REWARDS.get(lvl)
    if not reward: return
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    if reward["type"] == "gold":
        cursor.execute("UPDATE users SET gold = gold + ? WHERE user_id = ?", (reward["amount"], user_id))
    
    elif reward["type"] == "cyber_pack":
        amount = reward["amount"]
        for _ in range(amount):
            card_name = roll_pack(CYBER_PACK, 1.0)
            unit = UNIQUE_UNITS[card_name]
            variant = get_unit_variant()
            mult = UNIT_VARIANTS[variant]["mult"]
            hp = int(unit["hp"] * mult)
            atk = int(unit["atk"] * mult)
            cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                           (user_id, card_name, unit["rarity"], hp, atk, variant))
    
    elif reward["type"] == "unit_rarity":
        av_units = [n for n, u in UNIQUE_UNITS.items() if u["rarity"] == reward["rarity"]]
        if av_units:
            u_name = random.choice(av_units)
            u_data = UNIQUE_UNITS[u_name]
            variant = "обычный"
            mult = UNIT_VARIANTS[variant]["mult"]
            hp = int(u_data["hp"] * mult)
            atk = int(u_data["atk"] * mult)
            cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                           (user_id, u_name, u_data["rarity"], hp, atk, variant))
    
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(user_id)
    
    try:
        BOT.send_message(user_id, f"🎁 **Награда Сай-Фай Ад!**\nВы достигли уровня {lvl} и получили: *{reward['name']}*!", parse_mode="Markdown")
    except:
        pass

def get_equipped_team(user_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, card_name, rarity, level, hp, atk, variant FROM inventory WHERE user_id = ? AND is_equipped = 1", (user_id,))
    cards = cursor.fetchall()
    return_db_connection(conn)
    return [{"id": c[0], "name": c[1], "rarity": c[2], "level": c[3], "hp": c[4], "atk": c[5], "variant": c[6]} for c in cards]

def generate_hp_bar(current, maximum, length=8):
    if maximum <= 0: return "░" * length
    percents = max(0, min(1, current / maximum))
    filled = int(round(percents * length))
    return "❤️" + "█" * filled + "░" * (length - filled)

def safe_edit(chat_id, message_id, text, reply_markup=None):
    try:
        BOT.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, 
                            parse_mode="Markdown", reply_markup=reply_markup)
    except ApiTelegramException as e:
        if "message is not modified" not in str(e):
            pass

def get_upgrade_cost(start_level, times):
    cost = 0
    for i in range(start_level, start_level + times):
        cost += int(200 + (i ** 2) * 85)
    return cost

def calculate_stats(base_hp, base_atk, level, variant="обычный"):
    mult = UNIT_VARIANTS[variant]["mult"]
    base_mult = 1 + (level - 1) * 0.30
    new_hp = int(base_hp * mult * base_mult)
    new_atk = int(base_atk * mult * base_mult)
    return new_hp, new_atk

def consolidate_inventory(user_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT card_name, rarity, level, hp, atk, variant, COUNT(*) as count, MIN(id) as keep_id
        FROM inventory 
        WHERE user_id = ?
        GROUP BY card_name, rarity, level, hp, atk, variant
        HAVING COUNT(*) > 1
    """, (user_id,))
    
    duplicates = cursor.fetchall()
    
    for dup in duplicates:
        card_name, rarity, level, hp, atk, variant, count, keep_id = dup
        cursor.execute("""
            DELETE FROM inventory 
            WHERE user_id = ? AND card_name = ? AND rarity = ? AND level = ? AND hp = ? AND atk = ? AND variant = ?
            AND id != ?
        """, (user_id, card_name, rarity, level, hp, atk, variant, keep_id))
    
    conn.commit()
    return_db_connection(conn)

def create_unit(user_id, card_name, variant=None):
    if variant is None:
        variant = get_unit_variant()
    
    unit = UNIQUE_UNITS[card_name]
    mult = UNIT_VARIANTS[variant]["mult"]
    hp = int(unit["hp"] * mult)
    atk = int(unit["atk"] * mult)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                   (user_id, card_name, unit["rarity"], hp, atk, variant))
    conn.commit()
    return_db_connection(conn)
    
    return variant, hp, atk

def count_world_units(card_name):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM inventory WHERE card_name = ?", (card_name,))
    count = cursor.fetchone()[0]
    return_db_connection(conn)
    return count

def count_variant_units(card_name, variant):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM inventory WHERE card_name = ? AND variant = ?", (card_name, variant))
    count = cursor.fetchone()[0]
    return_db_connection(conn)
    return count

# --- МУЛЬТИ-ОТКРЫТИЕ ПАКОВ ---
@BOT.callback_query_handler(func=lambda c: c.data.startswith("multiopen_"))
def multi_open_pack(callback):
    parts = callback.data.split("_")
    pack_type = parts[1]
    amount = int(parts[2])
    
    user = get_user(callback.from_user.id)
    cost = 1500 * amount
    
    if user["gold"] < cost:
        return BOT.answer_callback_query(callback.id, f"❌ Недостаточно золота! Нужно: {cost} 💰", show_alert=True)
    
    luck = float(get_setting("luck_multiplier", "1.0"))
    
    if pack_type == "ghost":
        pack_name = "Гост Пеппер пак 🌶️"
        pack_chances = GHOST_PEPPER_PACK
    else:
        pack_name = "Кибер-Пак 💾"
        pack_chances = CYBER_PACK
    
    results = {}
    for _ in range(amount):
        card_name = roll_pack(pack_chances, luck)
        results[card_name] = results.get(card_name, 0) + 1
    
    update_user_stats(callback.from_user.id, gold=-cost)
    
    for card_name, count in results.items():
        for _ in range(count):
            create_unit(callback.from_user.id, card_name, get_unit_variant())
    
    consolidate_inventory(callback.from_user.id)
    
    result_text = f"📦 **МУЛЬТИ-ОТКРЫТИЕ {pack_name}** x{amount}\n\n"
    result_text += "🎴 **Полученные юниты:**\n"
    for card_name, count in sorted(results.items(), key=lambda x: x[1], reverse=True):
        unit = UNIQUE_UNITS[card_name]
        color = RARITY_COLORS.get(unit['rarity'], '')
        result_text += f"▪️ {color} {card_name} [{unit['rarity']}] x{count}\n"
    
    result_text += f"\n💰 Потрачено: {cost} золота"
    result_text += f"\n🔮 Удача: {luck}x"
    
    safe_edit(callback.message.chat.id, callback.message.message_id, result_text)

# --- МУЛЬТИ-ПРИЗЫВ ---
@BOT.callback_query_handler(func=lambda c: c.data.startswith("multisummon_"))
def multi_summon(callback):
    amount = int(callback.data.split("_")[1])
    user = get_user(callback.from_user.id)
    cost = 100 * amount
    
    if user["gold"] < cost:
        return BOT.answer_callback_query(callback.id, f"❌ Недостаточно золота! Нужно: {cost} 💰", show_alert=True)
    
    luck = float(get_setting("luck_multiplier", "1.0"))
    
    chances = {}
    total = 0.0
    for rarity, data in RARITIES.items():
        chance = data["chance"]
        if rarity != "Обычная":
            chance *= luck
        chances[rarity] = chance
        total += chance
    
    normalized_chances = {r: c / total for r, c in chances.items()}
    
    results = {}
    for _ in range(amount):
        rand = random.random()
        cumulative = 0
        selected_rarity = "Обычная"
        for rarity, chance in normalized_chances.items():
            cumulative += chance
            if rand <= cumulative:
                selected_rarity = rarity
                break
        
        available_units = [name for name, u in UNIQUE_UNITS.items() if u["rarity"] == selected_rarity]
        if not available_units:
            available_units = ["Код-Гравер"]
        
        card_name = random.choice(available_units)
        results[card_name] = results.get(card_name, 0) + 1
    
    update_user_stats(callback.from_user.id, gold=-cost)
    
    for card_name, count in results.items():
        for _ in range(count):
            create_unit(callback.from_user.id, card_name, get_unit_variant())
    
    consolidate_inventory(callback.from_user.id)
    
    result_text = f"🔮 **МУЛЬТИ-СИНТЕЗ** x{amount}\n\n"
    result_text += "🎴 **Созданные конструкты:**\n"
    for card_name, count in sorted(results.items(), key=lambda x: x[1], reverse=True):
        unit = UNIQUE_UNITS[card_name]
        color = RARITY_COLORS.get(unit['rarity'], '')
        result_text += f"▪️ {color} {card_name} [{unit['rarity']}] x{count}\n"
    
    result_text += f"\n💰 Потрачено: {cost} золота"
    result_text += f"\n🔮 Удача: {luck}x"
    
    safe_edit(callback.message.chat.id, callback.message.message_id, result_text)

# --- КЛАВИАТУРА С КАТЕГОРИЯМИ ---
def main_keyboard(user_id):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add("🎮 Игровой центр", "📊 Рейтинги", "📖 Индекс")
    if user_id == ADMIN_ID or user_id == ADMIN_ID_2:
        kb.add("👑 Админ Панель")
    return kb

@BOT.message_handler(func=lambda m: m.text == "🎮 Игровой центр")
def game_center(message):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add("👤 Профиль", "🎒 Инвентарь", "🔮 Призыв карт", "🏪 Магазин/Паки", 
           "🏰 Данж", "👹 Босс Файт", "🎫 Боевой Пасс", "🔧 Крафты", "♾ Бесконечный", "⬅️ Назад")
    BOT.send_message(message.chat.id, "🎮 **Игровой центр**\nВыберите нужный раздел:", reply_markup=kb)

@BOT.message_handler(func=lambda m: m.text == "📊 Рейтинги")
def ratings_menu(message):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add("🏆 Топ", "♾ Топ Бесконечный", "⬅️ Назад")
    BOT.send_message(message.chat.id, "📊 **Рейтинги**\nВыберите категорию:", reply_markup=kb)

@BOT.message_handler(func=lambda m: m.text == "⬅️ Назад")
def back_to_main(message):
    BOT.send_message(message.chat.id, "⬅️ Возврат в главное меню", reply_markup=main_keyboard(message.from_user.id))

@BOT.message_handler(commands=['start'])
def start_cmd(message):
    get_user(message.from_user.id, message.from_user.first_name)
    BOT.send_message(message.chat.id, "⚙️ Кибер-RPG Бот запущен!", 
                    reply_markup=main_keyboard(message.from_user.id))

# --- ПРОФИЛЬ ---
@BOT.message_handler(func=lambda m: m.text == "👤 Профиль")
def profile_menu(message):
    user = get_user(message.from_user.id, message.from_user.first_name)
    team = get_equipped_team(message.from_user.id)
    team_text = ""
    for c in team:
        color = RARITY_COLORS.get(c['rarity'], '')
        variant_label = UNIT_VARIANTS.get(c.get("variant", "обычный"), {}).get("label", "")
        team_text += f" ▪️ {color} {c['name']} [Ур. {c['level']}] [⚔️{c['atk']}] {variant_label}\n"
    if not team_text:
        team_text = " Отряд пуст."
    
    if user["pass_lvl"] < 20:
        needed = get_pass_exp_required(user["pass_lvl"])
        progress = f"{user['pass_exp']}/{needed} XP"
    else:
        progress = "МАКСИМУМ ✅"
    
    text = f"👤 **ПРОФИЛЬ ИГРОКА:** {user['username']}\n\n" \
           f"🏆 Кубки: **{user['trophies']}**\n" \
           f"💰 Золото: {user['gold']} 💰\n" \
           f"⭐ Опыт: {user['exp']} XP\n" \
           f"🎫 Боевой Пасс: **{user['pass_lvl']}/20** ({progress})\n" \
           f"🔓 Слотов отряда: **{user['slots_unlocked']}/4**\n" \
           f"📈 Множитель Золота: `+{user['mult_gold_lvl']*25}%` | Урона: `+{user['mult_atk_lvl']*15}%`\n" \
           f"♾ Рекорд волн: **{user['endless_waves']}**\n\n" \
           f"🛡 **Активный боевой сектор:**\n{team_text}"
    BOT.send_message(message.chat.id, text, parse_mode="Markdown")

# --- ИНВЕНТАРЬ ---
def send_inventory(chat_id, user_id, page=0):
    consolidate_inventory(user_id)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, card_name, rarity, level, hp, atk, is_equipped, variant FROM inventory WHERE user_id = ?", (user_id,))
    cards = cursor.fetchall()
    return_db_connection(conn)
    
    if not cards:
        return BOT.send_message(chat_id, "🎒 В вашем терминале нет активных юнитов.")
        
    limit = 10
    total_pages = (len(cards) + limit - 1) // limit
    page = max(0, min(page, total_pages - 1))
    
    start_idx = page * limit
    end_idx = start_idx + limit
    page_cards = cards[start_idx:end_idx]
    
    text = f"🎒 **Ваш реестр боевых юнитов (Страница {page+1}/{total_pages}):**\nВыберите модель для настройки:"
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    for c in page_cards:
        color = RARITY_COLORS.get(c[2], '')
        status = "🛡 [АКТИВЕН] " if c[6] == 1 else ""
        variant_label = UNIT_VARIANTS.get(c[7] if len(c) > 7 else "обычный", {}).get("label", "")
        extra = ""
        if c[2] == "УЛЬТРА":
            extra = " 💀[Яд x10]"
        elif c[2] == "Эксклюзив" and c[1] == "Цифровой Ярон":
            extra = " 👑[Доминион x5]"
        kb.add(types.InlineKeyboardButton(f"{status}{color} {c[1]} [{c[2]}]{extra} {variant_label} Ур.{c[3]} ❤️{c[4]}/⚔️{c[5]}", 
                                         callback_data=f"inv_{c[0]}_{page}"))
        
    nav_buttons = []
    if page > 0:
        nav_buttons.append(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"invpage_{page-1}"))
    if page < total_pages - 1:
        nav_buttons.append(types.InlineKeyboardButton("Вперед ➡️", callback_data=f"invpage_{page+1}"))
        
    if nav_buttons:
        kb.row(*nav_buttons)
        
    BOT.send_message(chat_id, text, reply_markup=kb)

@BOT.message_handler(func=lambda m: m.text == "🎒 Инвентарь")
def inventory_menu_msg(message):
    send_inventory(message.chat.id, message.from_user.id, 0)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("invpage_"))
def inventory_page_cb(callback):
    page = int(callback.data.split("_")[1])
    try: BOT.delete_message(callback.message.chat.id, callback.message.message_id)
    except: pass
    send_inventory(callback.message.chat.id, callback.from_user.id, page)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("inv_"))
def process_select_card(callback):
    try:
        parts = callback.data.split("_")
        card_id = int(parts[1])
        from_page = int(parts[2])
        show_card_details(callback.message.chat.id, callback.message.message_id, card_id, from_page)
    except Exception as e:
        print(f"Ошибка выбора карты: {e}")
        BOT.answer_callback_query(callback.id, "❌ Не удалось загрузить параметры юнита.", show_alert=True)

def show_card_details(chat_id, message_id, card_id, from_page):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, card_name, rarity, level, hp, atk, is_equipped, variant FROM inventory WHERE id = ?", (card_id,))
    card = cursor.fetchone()
    return_db_connection(conn)
    if not card: return

    kb = types.InlineKeyboardMarkup(row_width=3)
    
    if card[6] == 1:
        kb.add(types.InlineKeyboardButton("❌ Деактивировать", callback_data=f"eq_0_{card_id}_{from_page}"))
    else:
        kb.add(types.InlineKeyboardButton("🛡 Активировать в сектор", callback_data=f"eq_1_{card_id}_{from_page}"))
    
    bulk_opts = [1, 10, 25, 50, 100]
    row = []
    for opt in bulk_opts:
        cost = get_upgrade_cost(card[3], opt)
        row.append(types.InlineKeyboardButton(f"+{opt} (💰{cost})", callback_data=f"bulkup_{opt}_{card_id}_{from_page}"))
        if len(row) == 3:
            kb.row(*row)
            row = []
    if row: kb.row(*row)
    
    kb.add(types.InlineKeyboardButton("⬅️ Вернуться в Инвентарь", callback_data=f"invpage_{from_page}"))
    
    color = RARITY_COLORS.get(card[2], '')
    variant_label = UNIT_VARIANTS.get(card[7] if len(card) > 7 else "обычный", {}).get("label", "")
    
    card_text = f"🃏 Модель конструкта:\n" \
                f"📊 Редкость системы: {color} {card[2]}\n" \
                f"⭐ Текущий ранг: **Уровень {card[3]}**\n" \
                f"❤️ Запас прочности (HP): {card[4]}\n" \
                f"⚔️ Атакующий потенциал (ATK): {card[5]}\n" \
                f"💎 Вариант: {variant_label if variant_label else 'Обычный'}"
    
    if card[2] == "УЛЬТРА" and card[1] == "Властелин Бездны":
        card_text += f"\n\n💀 **УНИКАЛЬНАЯ МЕХАНИКА:**\n`Яд` - каждый 3-й удар наносится в 10-кратном размере!"
    elif card[2] == "Эксклюзив" and card[1] == "Цифровой Ярон":
        card_text += f"\n\n👑 **УНИКАЛЬНАЯ МЕХАНИКА:**\n`Абсолютный доминион` - урон против боссов увеличен в 5 раз!"
    
    safe_edit(chat_id, message_id, card_text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("bulkup_"))
def process_bulk_upgrade(callback):
    parts = callback.data.split("_")
    times = int(parts[1])
    card_id = int(parts[2])
    from_page = int(parts[3])
    
    user = get_user(callback.from_user.id)
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT level, card_name, variant FROM inventory WHERE id = ?", (card_id,))
    card = cursor.fetchone()
    
    if not card:
        return_db_connection(conn)
        return
        
    current_level, card_name, variant = card[0], card[1], card[2] if len(card) > 2 else "обычный"
    cost = get_upgrade_cost(current_level, times)
    
    if user["gold"] < cost:
        return_db_connection(conn)
        return BOT.answer_callback_query(callback.id, f"❌ Требуется: {cost} 💰", show_alert=True)
        
    new_level = current_level + times
    base_stats = UNIQUE_UNITS.get(card_name, {"hp": 100, "atk": 10})
    
    new_hp, new_atk = calculate_stats(base_stats["hp"], base_stats["atk"], new_level, variant)
        
    cursor.execute("UPDATE inventory SET level = ?, hp = ?, atk = ? WHERE id = ?", (new_level, new_hp, new_atk, card_id))
    conn.commit()
    return_db_connection(conn)
    
    update_user_stats(callback.from_user.id, gold=-cost)
    BOT.answer_callback_query(callback.id, f"🎉 Успешно модернизировано на +{times} уровней!\n❤️ HP: {new_hp}\n⚔️ ATK: {new_atk}", show_alert=True)
    show_card_details(callback.message.chat.id, callback.message.message_id, card_id, from_page)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("eq_"))
def process_equip(callback):
    parts = callback.data.split("_")
    action = int(parts[1])
    card_id = int(parts[2])
    from_page = int(parts[3])
    
    user = get_user(callback.from_user.id)
    team = get_equipped_team(callback.from_user.id)
    if action == 1 and len(team) >= user["slots_unlocked"]:
        return BOT.answer_callback_query(callback.id, f"❌ Достигнут лимит отряда ({user['slots_unlocked']} юнита)!", show_alert=True)
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE inventory SET is_equipped = ? WHERE id = ?", (action, card_id))
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    show_card_details(callback.message.chat.id, callback.message.message_id, card_id, from_page)

# --- ПРИЗЫВ КАРТ ---
@BOT.message_handler(func=lambda m: m.text == "🔮 Призыв карт")
def summon_menu(message):
    user = get_user(message.from_user.id)
    luck = float(get_setting("luck_multiplier", "1.0"))
    
    chances_info = []
    total_chance = 0.0
    for rarity, data in RARITIES.items():
        chance = data["chance"]
        if rarity != "Обычная":
            chance *= luck
        chances_info.append((rarity, chance))
        total_chance += chance
        
    rates_info = "\n".join([f"• {RARITY_COLORS.get(r, '')} *{r}*: {(c/total_chance)*100:.2f}%" for r, c in chances_info])
    
    text = f"🔮 **Синтезатор Конструктов**\n\n💰 Твое золото: {user['gold']} 💰\n🎟 Цена синтеза: **100 золота**\n🔮 Множитель удачи: `{luck}x`\n\n📊 **Шансы генерации:**\n{rates_info}\n\n💎 **Шансы на варианты:**\n• Золотой (+15%): 10%\n• Алмазный (+40%): 1.5%"
    
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("1x Синтез 💰100", callback_data="buy_summon"),
        types.InlineKeyboardButton("5x Синтез 💰500", callback_data="multisummon_5"),
        types.InlineKeyboardButton("10x Синтез 💰1000", callback_data="multisummon_10"),
        types.InlineKeyboardButton("25x Синтез 💰2500", callback_data="multisummon_25")
    )
    
    BOT.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "buy_summon")
def process_summon(callback):
    user = get_user(callback.from_user.id)
    if user["gold"] < 100:
        BOT.answer_callback_query(callback.id, "❌ Не хватает золота!", show_alert=True)
        return

    luck = float(get_setting("luck_multiplier", "1.0"))
    chances = {}
    total = 0.0
    for rarity, data in RARITIES.items():
        chance = data["chance"]
        if rarity != "Обычная":
            chance *= luck
        chances[rarity] = chance
        total += chance
        
    normalized_chances = {r: c / total for r, c in chances.items()}

    rand = random.random()
    cumulative = 0
    selected_rarity = "Обычная"
    for rarity, chance in normalized_chances.items():
        cumulative += chance
        if rand <= cumulative:
            selected_rarity = rarity
            break
            
    available_units = [name for name, u in UNIQUE_UNITS.items() if u["rarity"] == selected_rarity]
    if not available_units:
        available_units = ["Код-Гравер"]
        selected_rarity = "Обычная"
        
    card_name = random.choice(available_units)
    variant = get_unit_variant()
    variant_label = UNIT_VARIANTS[variant]["label"]
    color = RARITY_COLORS.get(selected_rarity, '')
    
    update_user_stats(callback.from_user.id, gold=-100)
    variant, hp, atk = create_unit(callback.from_user.id, card_name, variant)
    
    consolidate_inventory(callback.from_user.id)

    safe_edit(callback.message.chat.id, callback.message.message_id,
              f"✨ **Новый конструкт синтезирован!**\n\n🃏 Юнит: {color} **{card_name}**\n📊 Тип: `{selected_rarity}`\n⭐ Ранг: `Ур. 1`\n❤️ HP: {hp} | ⚔️ ATK: {atk}\n🔮 Системная удача: `{luck}x`\n{variant_label}")

# --- МАГАЗИН ---
@BOT.message_handler(func=lambda m: m.text == "🏪 Магазин/Паки")
def shop_menu(message):
    user = get_user(message.from_user.id)
    text = f"🏪 **Торговый Хаб Системы**\n\n💰 Твой баланс: {user['gold']} 💰\n\nВыбери необходимый отсек для взаимодействия:"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("📦 Сектор Контейнеров (Паки моделей)", callback_data="shop_sector_packs"),
        types.InlineKeyboardButton("⚡ Сектор Модернизации (Магазин Прокачек)", callback_data="shop_sector_upgrades")
    )
    BOT.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "shop_main_menu")
def shop_main_menu_cb(callback):
    user = get_user(callback.from_user.id)
    text = f"🏪 **Торговый Хаб Системы**\n\n💰 Твой баланс: {user['gold']} 💰\n\nВыбери необходимый отсек для взаимодействия:"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("📦 Сектор Контейнеров (Паки моделей)", callback_data="shop_sector_packs"),
        types.InlineKeyboardButton("⚡ Сектор Модернизации (Магазин Прокачек)", callback_data="shop_sector_upgrades")
    )
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "shop_sector_packs")
def shop_packs_cb(callback):
    user = get_user(callback.from_user.id)
    text = f"📦 **Сектор Контейнеров моделей**\n\n" \
           f"💰 Твой баланс: {user['gold']} 💰\n\n" \
           f"Выберите желаемый пак для покупки. Стоимость любого пака — **1500 золота**."
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🌶️ Гост Пеппер x1 (💰1500)", callback_data="buy_ghost_pepper_pack"),
        types.InlineKeyboardButton("💾 Кибер-Пак x1 (💰1500)", callback_data="buy_cyber_pack"),
        types.InlineKeyboardButton("🌶️ Гост Пеппер x3 (💰4500)", callback_data="multiopen_ghost_3"),
        types.InlineKeyboardButton("💾 Кибер-Пак x3 (💰4500)", callback_data="multiopen_cyber_3"),
        types.InlineKeyboardButton("🌶️ Гост Пеппер x5 (💰7500)", callback_data="multiopen_ghost_5"),
        types.InlineKeyboardButton("💾 Кибер-Пак x5 (💰7500)", callback_data="multiopen_cyber_5"),
        types.InlineKeyboardButton("⬅️ Вернуться в Хаб", callback_data="shop_main_menu")
    )
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data in ["buy_ghost_pepper_pack", "buy_cyber_pack"])
def open_special_pack(callback):
    user = get_user(callback.from_user.id)
    if user["gold"] < 1500:
        return BOT.answer_callback_query(callback.id, "❌ Недостаточно золота для покупки пака!", show_alert=True)
        
    luck = float(get_setting("luck_multiplier", "1.0"))
    
    if callback.data == "buy_ghost_pepper_pack":
        pack_name = "Гост Пеппер пак 🌶️"
        pack_chances = GHOST_PEPPER_PACK
    else:
        pack_name = "Кибер-Пак 💾"
        pack_chances = CYBER_PACK
        
    card_name = roll_pack(pack_chances, luck)
    color = RARITY_COLORS.get(UNIQUE_UNITS[card_name]['rarity'], '')
    
    update_user_stats(callback.from_user.id, gold=-1500)
    
    variant = get_unit_variant()
    variant_label = UNIT_VARIANTS[variant]["label"]
    variant, hp, atk = create_unit(callback.from_user.id, card_name, variant)
    
    consolidate_inventory(callback.from_user.id)
    
    safe_edit(callback.message.chat.id, callback.message.message_id,
              f"📦 **{pack_name} ОТКРЫТ!**\n\n" \
              f"🔥 Вы получили: {color} **{card_name}**\n" \
              f"📊 Класс редкости: `[{UNIQUE_UNITS[card_name]['rarity']}]`\n" \
              f"❤️ HP: {hp} | ⚔️ ATK: {atk}\n" \
              f"💎 Вариант: {variant_label if variant_label else 'Обычный'}\n" \
              f"🔮 Системная удача: `{luck}x`")

# --- ПРОКАЧКИ ---
@BOT.callback_query_handler(func=lambda c: c.data == "shop_sector_upgrades")
def shop_upgrades_cb(callback):
    user = get_user(callback.from_user.id)
    
    slot_cost = 6500
    gold_lvl = user["mult_gold_lvl"]
    atk_lvl = user["mult_atk_lvl"]
    
    gold_up_cost = 1000 + (gold_lvl * 1200)
    atk_up_cost = 1500 + (atk_lvl * 1500)
    
    text = f"⚡ **ЦЕНТР МОДЕРНИЗАЦИИ ТЕРМИНАЛА**\n\n" \
           f"💰 Твое золото: {user['gold']} 💰\n\n" \
           f"⚙️ **Текущая конфигурация:**\n" \
           f"▪️ Доступно мест в отряде: **{user['slots_unlocked']}/4**\n" \
           f"▪️ Бонус к золоту: **+{gold_lvl * 25}%** (Ур. {gold_lvl})\n" \
           f"▪️ Системный урон отряда: **+{atk_lvl * 15}%** (Ур. {atk_lvl})\n\n" \
           f"Выберите улучшение ядра:"
           
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    if user["slots_unlocked"] < 4:
        kb.add(types.InlineKeyboardButton(f"🔓 Открыть 4-й слот отряда (💰{slot_cost})", callback_data="up_buy_slot"))
    else:
        kb.add(types.InlineKeyboardButton(f"✅ 4-й слот разблокирован максимальный", callback_data="void_click"))
        
    kb.add(types.InlineKeyboardButton(f"💰 Множитель золота +25% (💰{gold_up_cost})", callback_data="up_buy_gold"))
    kb.add(types.InlineKeyboardButton(f"⚔️ Множитель урона отряда +15% (💰{atk_up_cost})", callback_data="up_buy_atk"))
    kb.add(types.InlineKeyboardButton("⬅️ Вернуться в Хаб", callback_data="shop_main_menu"))
    
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "up_buy_slot")
def buy_slot_proc(callback):
    user = get_user(callback.from_user.id)
    slot_cost = 6500
    if user["slots_unlocked"] >= 4:
        return BOT.answer_callback_query(callback.id, "❌ Четвертый слот уже функционирует!", show_alert=True)
    if user["gold"] < slot_cost:
        return BOT.answer_callback_query(callback.id, f"❌ Требуется: 💰{slot_cost} золота", show_alert=True)
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET slots_unlocked = 4, gold = gold - ? WHERE user_id = ?", (slot_cost, callback.from_user.id))
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    BOT.answer_callback_query(callback.id, "🎉 Модернизация завершена! 4-й слот отряда активирован.", show_alert=True)
    shop_upgrades_cb(callback)

@BOT.callback_query_handler(func=lambda c: c.data == "up_buy_gold")
def buy_gold_proc(callback):
    user = get_user(callback.from_user.id)
    gold_lvl = user["mult_gold_lvl"]
    cost = 1000 + (gold_lvl * 1200)
    
    if user["gold"] < cost:
        return BOT.answer_callback_query(callback.id, f"❌ Недостаточно средств. Нужно: 💰{cost}", show_alert=True)
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET gold = gold - ? WHERE user_id = ?", (cost, callback.from_user.id))
    cursor.execute("UPDATE users SET mult_gold_lvl = mult_gold_lvl + 1 WHERE user_id = ?", (callback.from_user.id,))
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    BOT.answer_callback_query(callback.id, f"🎉 Множитель золота повышен до Ур. {gold_lvl + 1}!", show_alert=True)
    shop_upgrades_cb(callback)

@BOT.callback_query_handler(func=lambda c: c.data == "up_buy_atk")
def buy_atk_proc(callback):
    user = get_user(callback.from_user.id)
    atk_lvl = user["mult_atk_lvl"]
    cost = 1500 + (atk_lvl * 1500)
    
    if user["gold"] < cost:
        return BOT.answer_callback_query(callback.id, f"❌ Недостаточно средств. Нужно: 💰{cost}", show_alert=True)
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET gold = gold - ? WHERE user_id = ?", (cost, callback.from_user.id))
    cursor.execute("UPDATE users SET mult_atk_lvl = mult_atk_lvl + 1 WHERE user_id = ?", (callback.from_user.id,))
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    BOT.answer_callback_query(callback.id, f"🎉 Множитель урона отряда повышен до Ур. {atk_lvl + 1}!", show_alert=True)
    shop_upgrades_cb(callback)

# --- БОЕВОЙ ПАСС ---
@BOT.message_handler(func=lambda m: m.text == "🎫 Боевой Пасс")
def view_battle_pass(message):
    user = get_user(message.from_user.id)
    
    if user["pass_lvl"] < 20:
        needed = get_pass_exp_required(user["pass_lvl"])
        progress = f"{user['pass_exp']}/{needed} XP"
    else:
        progress = "МАКСИМУМ ✅"
    
    text = f"🎫 **САЙ-ФАЙ АД — СЕЗОН 1**\n\n" \
           f"⭐ Ваш уровень: **{user['pass_lvl']} / 20**\n" \
           f"📊 Прогресс: `[{progress}]`\n\n" \
           f"📜 **Список системных наград:**\n"
           
    for lvl in range(1, 21):
        if user["pass_lvl"] >= lvl:
            status = "✅ Получено"
        else:
            needed_lvl = get_pass_exp_required(lvl)
            status = f"🔒 Требуется {needed_lvl} XP"
        text += f"▪️ **Ур. {lvl}**: {PASS_REWARDS[lvl]['name']} — *{status}*\n"
        
    BOT.send_message(message.chat.id, text, parse_mode="Markdown")

# --- ИНДЕКС ---
@BOT.message_handler(func=lambda m: m.text == "📖 Индекс")
def index_msg(message):
    send_index(message.chat.id, 0)

def send_index(chat_id, page=0):
    limit = 10
    total_pages = (len(INDEX_UNITS) + limit - 1) // limit
    page = max(0, min(page, total_pages - 1))
    
    start_idx = page * limit
    end_idx = start_idx + limit
    page_units = INDEX_UNITS[start_idx:end_idx]
    
    text = f"📖 **ИНДЕКС ВСЕХ МОДЕЛЕЙ (Стр. {page+1}/{total_pages}):**\nЗдесь можно изучить базовые характеристики:"
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    for u_name in page_units:
        rar = UNIQUE_UNITS[u_name]["rarity"]
        color = RARITY_COLORS.get(rar, '')
        kb.add(types.InlineKeyboardButton(f"🔬 {color} [{rar}] {u_name}", callback_data=f"idxinfo_{UNITS_LIST.index(u_name)}_{page}"))
        
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"idxpage_{page-1}"))
    if page < total_pages - 1:
        nav.append(types.InlineKeyboardButton("Вперед ➡️", callback_data=f"idxpage_{page+1}"))
    if nav: kb.row(*nav)
    
    BOT.send_message(chat_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("idxpage_"))
def index_page_cb(callback):
    page = int(callback.data.split("_")[1])
    try: BOT.delete_message(callback.message.chat.id, callback.message.message_id)
    except: pass
    send_index(callback.message.chat.id, page)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("idxinfo_"))
def index_info_cb(callback):
    _, u_idx, from_page = callback.data.split("_")
    u_idx, from_page = int(u_idx), int(from_page)
    
    u_name = UNITS_LIST[u_idx]
    unit = UNIQUE_UNITS[u_name]
    
    kb = types.InlineKeyboardMarkup()
    
    total_count = count_world_units(u_name)
    gold_count = count_variant_units(u_name, "золотой")
    diamond_count = count_variant_units(u_name, "алмазный")
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM inventory WHERE user_id = ? AND card_name = ?", 
                   (callback.from_user.id, u_name))
    player_count = cursor.fetchone()[0]
    return_db_connection(conn)
    
    kb.add(types.InlineKeyboardButton("⬅️ К индексу", callback_data=f"idxpage_{from_page}"))
    
    color = RARITY_COLORS.get(unit['rarity'], '')
    
    if unit["rarity"] == "Супер":
        text = f"🔬 **Анализ модели:** {color} {u_name}\n" \
               f"📊 Редкость: `Супер`\n\n" \
               f"⚠️ **[ДАННЫЕ ЗАБЛОКИРОВАНЫ]**\nХарактеристики данной сверхсущности строго засекречены протоколом безопасности!"
    elif unit["rarity"] in ["УЛЬТРА", "Эксклюзив"]:
        text = f"🔬 **Анализ модели:** {color} {u_name}\n" \
               f"📊 Редкость: `{unit['rarity']}`\n\n" \
               f"⚠️ **[НЕИЗВЕСТНАЯ СУЩНОСТЬ]**\nДанная модель отсутствует в официальном индексе!"
    else:
        text = f"🔬 **Анализ модели:** {color} {u_name}\n" \
               f"📊 Базовая редкость: {unit['rarity']}\n" \
               f"❤️ Начальная прочность (HP): {unit['hp']}\n" \
               f"⚔️ Начальная атака (ATK): {unit['atk']}"
    
    text += f"\n\n📊 **МИРОВАЯ СТАТИСТИКА:**\n"
    text += f"▪️ Всего в мире: **{total_count}**\n"
    text += f"▪️ ⭐ Золотых: **{gold_count}**\n"
    text += f"▪️ 💎 Алмазных: **{diamond_count}**\n"
    text += f"▪️ У вас копий: **x{player_count if player_count > 0 else 0}**\n"
    
    if player_count > 1:
        text += f"▪️ В одном слоте: x{player_count}"
               
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

# --- КРАФТЫ ---
@BOT.message_handler(func=lambda m: m.text == "🔧 Крафты")
def crafts_menu(message):
    user = get_user(message.from_user.id)
    
    text = f"🔧 **ЦЕНТР КРАФТА**\n\n" \
           f"💰 Твой баланс: {user['gold']} 💰\n\n" \
           f"Выберите крафт:"
    
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("👑 Цифровой Ярон (Эксклюзив)", callback_data="craft_yaron"),
        types.InlineKeyboardButton("🌑 Теневой Апостол (Супер)", callback_data="craft_apostol")
    )
    
    BOT.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=kb)

# КРАФТ ЦИФРОВОГО ЯРОНА
@BOT.callback_query_handler(func=lambda c: c.data == "craft_yaron")
def craft_yaron_menu(callback):
    user = get_user(callback.from_user.id)
    
    required_units = [
        {"name": "Ghost Pepper", "rarity": "Супер"},
        {"name": "Космический Левиафан", "rarity": "Супер"},
        {"name": "Квантовый Титаник", "rarity": "Супер"},
        {"name": "Властелин Бездны", "rarity": "УЛЬТРА"}
    ]
    
    cost_gold = 500000
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    available = {}
    for req in required_units:
        cursor.execute("SELECT COUNT(*), id FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                       (callback.from_user.id, req["name"]))
        count, first_id = cursor.fetchone()
        available[req["name"]] = {"count": count, "first_id": first_id}
    
    return_db_connection(conn)
    
    can_craft = all(available[req["name"]]["count"] > 0 for req in required_units) and user["gold"] >= cost_gold
    
    text = f"👑 **КРАФТ: ЦИФРОВОЙ ЯРОН (Эксклюзив)**\n\n" \
           f"💰 Стоимость: **{cost_gold}** золота\n\n" \
           f"📋 **Требуемые компоненты:**\n"
    
    for req in required_units:
        count = available[req["name"]]["count"]
        color = RARITY_COLORS.get(req['rarity'], '')
        status = "✅" if count > 0 else "❌"
        text += f"▪️ {status} {color} {req['name']} [{req['rarity']}] — x1 (у вас: x{count})\n"
    
    text += f"\n{'✅ Вы можете скрафтить!' if can_craft else '❌ Не хватает компонентов или золота'}\n\n"
    text += f"⚠️ **ВНИМАНИЕ:** Юниты будут потрачены при крафте!"
    
    kb = types.InlineKeyboardMarkup(row_width=2)
    
    if can_craft:
        for req in required_units:
            if available[req["name"]]["count"] > 0:
                color = RARITY_COLORS.get(req['rarity'], '')
                kb.add(types.InlineKeyboardButton(
                    f"🎴 {color} {req['name']} (x{available[req['name']]['count']})", 
                    callback_data=f"select_yaron_{req['name']}"
                ))
        
        kb.add(types.InlineKeyboardButton("⚡ КРАФТНУТЬ ВСЕ АВТОМАТИЧЕСКИ", callback_data="craft_yaron_auto"))
    else:
        kb.add(types.InlineKeyboardButton("❌ Невозможно скрафтить", callback_data="void_click"))
    
    kb.add(types.InlineKeyboardButton("⬅️ Назад в Крафты", callback_data="craft_back"))
    
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "craft_back")
def craft_back(callback):
    crafts_menu(callback.message)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("select_yaron_"))
def select_yaron_unit(callback):
    unit_name = callback.data.split("_")[2]
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, card_name, rarity, level, hp, atk, variant FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                   (callback.from_user.id, unit_name))
    units = cursor.fetchall()
    return_db_connection(conn)
    
    if not units:
        return BOT.answer_callback_query(callback.id, "❌ У вас нет свободных копий этого юнита!", show_alert=True)
    
    text = f"🎴 **Выберите копию {unit_name} для крафта:**\n\n"
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    for u in units:
        color = RARITY_COLORS.get(u[2], '')
        variant_label = UNIT_VARIANTS.get(u[6] if len(u) > 6 else "обычный", {}).get("label", "")
        text += f"▪️ {color} Ур.{u[3]} ❤️{u[4]} ⚔️{u[5]} {variant_label}\n"
        kb.add(types.InlineKeyboardButton(
            f"Ур.{u[3]} {variant_label if variant_label else 'Обычный'}", 
            callback_data=f"use_yaron_{u[0]}_{unit_name}"
        ))
    
    kb.add(types.InlineKeyboardButton("⬅️ Назад", callback_data="craft_yaron"))
    
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

selected_for_yaron = {}

@BOT.callback_query_handler(func=lambda c: c.data.startswith("use_yaron_"))
def use_yaron_unit(callback):
    parts = callback.data.split("_")
    unit_id = int(parts[2])
    unit_name = parts[3]
    
    user_id = callback.from_user.id
    
    if user_id not in selected_for_yaron:
        selected_for_yaron[user_id] = []
    
    if unit_id in selected_for_yaron[user_id]:
        selected_for_yaron[user_id].remove(unit_id)
        BOT.answer_callback_query(callback.id, f"❌ Юнит убран из выбора", show_alert=False)
    else:
        selected_for_yaron[user_id].append(unit_id)
        BOT.answer_callback_query(callback.id, f"✅ Юнит добавлен в крафт", show_alert=False)
    
    craft_yaron_menu(callback)

@BOT.callback_query_handler(func=lambda c: c.data == "craft_yaron_auto")
def craft_yaron_auto(callback):
    user = get_user(callback.from_user.id)
    
    if user["gold"] < 500000:
        return BOT.answer_callback_query(callback.id, "❌ Недостаточно золота! Нужно 500,000 💰", show_alert=True)
    
    required_units = ["Ghost Pepper", "Космический Левиафан", "Квантовый Титаник", "Властелин Бездны"]
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    for unit_name in required_units:
        cursor.execute("SELECT COUNT(*) FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                       (callback.from_user.id, unit_name))
        count = cursor.fetchone()[0]
        if count < 1:
            return_db_connection(conn)
            return BOT.answer_callback_query(callback.id, f"❌ Нет свободных копий {unit_name}!", show_alert=True)
    
    for unit_name in required_units:
        cursor.execute("SELECT id FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0 LIMIT 1", 
                       (callback.from_user.id, unit_name))
        unit_id = cursor.fetchone()[0]
        cursor.execute("DELETE FROM inventory WHERE id = ?", (unit_id,))
    
    unit_data = UNIQUE_UNITS["Цифровой Ярон"]
    hp = unit_data["hp"]
    atk = unit_data["atk"]
    color = RARITY_COLORS.get("Эксклюзив", '')
    
    cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                   (callback.from_user.id, "Цифровой Ярон", "Эксклюзив", hp, atk, "обычный"))
    
    cursor.execute("UPDATE users SET gold = gold - 500000 WHERE user_id = ?", (callback.from_user.id,))
    
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    
    BOT.answer_callback_query(callback.id, "👑 ЦИФРОВОЙ ЯРОН СОЗДАН!", show_alert=True)
    
    BOT.send_message(callback.message.chat.id, 
                    f"👑 **КРАФТ УСПЕШЕН!**\n\n"
                    f"🎴 Создан: {color} **Цифровой Ярон** (Эксклюзив)\n"
                    f"❤️ HP: {hp}\n"
                    f"⚔️ ATK: {atk}\n"
                    f"💎 Уникальная механика: Абсолютный доминион - урон x5 против боссов\n\n"
                    f"⚠️ Потрачено: 500,000 💰 золота\n"
                    f"📊 Потрачены юниты: {', '.join(required_units)}")
    
    craft_yaron_menu(callback)

# КРАФТ ТЕНЕВОГО АПОСТОЛА
@BOT.callback_query_handler(func=lambda c: c.data == "craft_apostol")
def craft_apostol_menu(callback):
    user = get_user(callback.from_user.id)
    
    required_units = [
        {"name": "Симулякр Архитектора", "rarity": "Божественная"},
        {"name": "Первородный Нексус", "rarity": "Божественная"},
        {"name": "Ghost Pepper", "rarity": "Супер"}
    ]
    
    cost_gold = 100000
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    available = {}
    for req in required_units:
        cursor.execute("SELECT COUNT(*), id FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                       (callback.from_user.id, req["name"]))
        count, first_id = cursor.fetchone()
        available[req["name"]] = {"count": count, "first_id": first_id}
    
    return_db_connection(conn)
    
    can_craft = all(available[req["name"]]["count"] > 0 for req in required_units) and user["gold"] >= cost_gold
    
    text = f"🌑 **КРАФТ: ТЕНЕВОЙ АПОСТОЛ (Супер)**\n\n" \
           f"💰 Стоимость: **{cost_gold}** золота\n\n" \
           f"📋 **Требуемые компоненты:**\n"
    
    for req in required_units:
        count = available[req["name"]]["count"]
        color = RARITY_COLORS.get(req['rarity'], '')
        status = "✅" if count > 0 else "❌"
        text += f"▪️ {status} {color} {req['name']} [{req['rarity']}] — x1 (у вас: x{count})\n"
    
    text += f"\n{'✅ Вы можете скрафтить!' if can_craft else '❌ Не хватает компонентов или золота'}\n\n"
    text += f"⚠️ **ВНИМАНИЕ:** Юниты будут потрачены при крафте!"
    
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    if can_craft:
        for req in required_units:
            if available[req["name"]]["count"] > 0:
                color = RARITY_COLORS.get(req['rarity'], '')
                kb.add(types.InlineKeyboardButton(
                    f"🎴 {color} {req['name']} (x{available[req['name']]['count']})", 
                    callback_data=f"select_apostol_{req['name']}"
                ))
        
        kb.add(types.InlineKeyboardButton("⚡ КРАФТНУТЬ ВСЕ АВТОМАТИЧЕСКИ", callback_data="craft_apostol_auto"))
    else:
        kb.add(types.InlineKeyboardButton("❌ Невозможно скрафтить", callback_data="void_click"))
    
    kb.add(types.InlineKeyboardButton("⬅️ Назад в Крафты", callback_data="craft_back"))
    
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("select_apostol_"))
def select_apostol_unit(callback):
    unit_name = callback.data.split("_")[2]
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, card_name, rarity, level, hp, atk, variant FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                   (callback.from_user.id, unit_name))
    units = cursor.fetchall()
    return_db_connection(conn)
    
    if not units:
        return BOT.answer_callback_query(callback.id, "❌ У вас нет свободных копий этого юнита!", show_alert=True)
    
    text = f"🎴 **Выберите копию {unit_name} для крафта:**\n\n"
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    for u in units:
        color = RARITY_COLORS.get(u[2], '')
        variant_label = UNIT_VARIANTS.get(u[6] if len(u) > 6 else "обычный", {}).get("label", "")
        text += f"▪️ {color} Ур.{u[3]} ❤️{u[4]} ⚔️{u[5]} {variant_label}\n"
        kb.add(types.InlineKeyboardButton(
            f"Ур.{u[3]} {variant_label if variant_label else 'Обычный'}", 
            callback_data=f"use_apostol_{u[0]}_{unit_name}"
        ))
    
    kb.add(types.InlineKeyboardButton("⬅️ Назад", callback_data="craft_apostol"))
    
    safe_edit(callback.message.chat.id, callback.message.message_id, text, reply_markup=kb)

selected_for_apostol = {}

@BOT.callback_query_handler(func=lambda c: c.data.startswith("use_apostol_"))
def use_apostol_unit(callback):
    parts = callback.data.split("_")
    unit_id = int(parts[2])
    unit_name = parts[3]
    
    user_id = callback.from_user.id
    
    if user_id not in selected_for_apostol:
        selected_for_apostol[user_id] = []
    
    if unit_id in selected_for_apostol[user_id]:
        selected_for_apostol[user_id].remove(unit_id)
        BOT.answer_callback_query(callback.id, f"❌ Юнит убран из выбора", show_alert=False)
    else:
        selected_for_apostol[user_id].append(unit_id)
        BOT.answer_callback_query(callback.id, f"✅ Юнит добавлен в крафт", show_alert=False)
    
    craft_apostol_menu(callback)

@BOT.callback_query_handler(func=lambda c: c.data == "craft_apostol_auto")
def craft_apostol_auto(callback):
    user = get_user(callback.from_user.id)
    
    if user["gold"] < 100000:
        return BOT.answer_callback_query(callback.id, "❌ Недостаточно золота! Нужно 100,000 💰", show_alert=True)
    
    required_units = ["Симулякр Архитектора", "Первородный Нексус", "Ghost Pepper"]
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    for unit_name in required_units:
        cursor.execute("SELECT COUNT(*) FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0", 
                       (callback.from_user.id, unit_name))
        count = cursor.fetchone()[0]
        if count < 1:
            return_db_connection(conn)
            return BOT.answer_callback_query(callback.id, f"❌ Нет свободных копий {unit_name}!", show_alert=True)
    
    for unit_name in required_units:
        cursor.execute("SELECT id FROM inventory WHERE user_id = ? AND card_name = ? AND is_equipped = 0 LIMIT 1", 
                       (callback.from_user.id, unit_name))
        unit_id = cursor.fetchone()[0]
        cursor.execute("DELETE FROM inventory WHERE id = ?", (unit_id,))
    
    unit_data = UNIQUE_UNITS["Теневой Апостол"]
    hp = unit_data["hp"]
    atk = unit_data["atk"]
    color = RARITY_COLORS.get("Супер", '')
    
    cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                   (callback.from_user.id, "Теневой Апостол", "Супер", hp, atk, "обычный"))
    
    cursor.execute("UPDATE users SET gold = gold - 100000 WHERE user_id = ?", (callback.from_user.id,))
    
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    
    BOT.answer_callback_query(callback.id, "🌑 ТЕНЕВОЙ АПОСТОЛ СОЗДАН!", show_alert=True)
    
    BOT.send_message(callback.message.chat.id, 
                    f"🌑 **КРАФТ УСПЕШЕН!**\n\n"
                    f"🎴 Создан: {color} **Теневой Апостол** (Супер)\n"
                    f"❤️ HP: {hp}\n"
                    f"⚔️ ATK: {atk}\n\n"
                    f"⚠️ Потрачено: 100,000 💰 золота\n"
                    f"📊 Потрачены юниты: {', '.join(required_units)}")
    
    craft_apostol_menu(callback)

# --- ТОП ---
@BOT.message_handler(func=lambda m: m.text == "🏆 Топ")
def show_top_cups(message):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("SELECT user_id, username, trophies FROM users")
        all_users = cursor.fetchall()
        for user in all_users:
            cursor.execute("SELECT user_id FROM leaderboard WHERE user_id = ?", (user[0],))
            if cursor.fetchone():
                cursor.execute("UPDATE leaderboard SET trophies = ?, username = ? WHERE user_id = ?", 
                             (user[2], user[1], user[0]))
            else:
                cursor.execute("INSERT INTO leaderboard (user_id, username, trophies, week_start) VALUES (?, ?, ?, datetime('now'))",
                             (user[0], user[1], user[2]))
        
        cursor.execute("SELECT week_start FROM leaderboard LIMIT 1")
        row = cursor.fetchone()
        if row:
            try:
                week_start = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
                now = datetime.now()
                if (now - week_start).days >= 7:
                    conn.commit()
                    return_db_connection(conn)
                    reset_leaderboard()
                    conn = get_db_connection()
                    cursor = conn.cursor()
            except:
                pass
        
        cursor.execute("SELECT username, trophies FROM leaderboard ORDER BY trophies DESC LIMIT 10")
        rows = cursor.fetchall()
        conn.commit()
        return_db_connection(conn)
        
        time_left = get_week_time_left()
        
        text = "🏆 <b>НЕДЕЛЬНЫЙ РЕЙТИНГ ПО КУБКАМ</b>\n\n"
        text += f"⏳ До конца недели: {time_left}\n\n"
        text += "<b>🏅 НАГРАДЫ ПОБЕДИТЕЛЯМ:</b>\n"
        text += "🥇 1 место: 150к 💰 + Алмазный Супер\n"
        text += "🥈 2 место: 100к 💰 + Золотой Супер\n"
        text += "🥉 3 место: 50к 💰 + Супер\n\n"
        text += "<b>📊 ТЕКУЩИЙ РЕЙТИНГ:</b>\n"
        
        if not rows:
            text += "\n⚠️ Пока нет участников в рейтинге!"
        else:
            for i, r in enumerate(rows, 1):
                safe_name = html.escape(r[0] if r[0] else "Unknown Operator")
                medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
                text += f"{medal} <b>{safe_name}</b> — {r[1]} 🏆\n"
            
        BOT.send_message(message.chat.id, text, parse_mode="HTML")
    except Exception as e:
        print(f"Ошибка вывода лидерборда: {e}")
        try:
            BOT.send_message(message.chat.id, "❌ Не удалось загрузить рейтинг игроков в данный момент.")
        except:
            pass

# --- ТОП БЕСКОНЕЧНЫЙ ---
@BOT.message_handler(func=lambda m: m.text == "♾ Топ Бесконечный")
def show_top_endless(message):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("SELECT user_id, username, endless_waves FROM users WHERE endless_waves >= 25")
        endless_users = cursor.fetchall()
        for user in endless_users:
            cursor.execute("SELECT user_id FROM endless_leaderboard WHERE user_id = ?", (user[0],))
            if cursor.fetchone():
                cursor.execute("UPDATE endless_leaderboard SET waves = ?, username = ? WHERE user_id = ?", 
                             (user[2], user[1], user[0]))
            else:
                cursor.execute("INSERT INTO endless_leaderboard (user_id, username, waves, week_start) VALUES (?, ?, ?, datetime('now'))",
                             (user[0], user[1], user[2]))
        
        cursor.execute("SELECT week_start FROM endless_leaderboard LIMIT 1")
        row = cursor.fetchone()
        if row:
            try:
                week_start = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
                now = datetime.now()
                if (now - week_start).days >= 7:
                    conn.commit()
                    return_db_connection(conn)
                    reset_leaderboard()
                    conn = get_db_connection()
                    cursor = conn.cursor()
            except:
                pass
        
        cursor.execute("SELECT username, waves FROM endless_leaderboard WHERE waves >= 25 ORDER BY waves DESC LIMIT 10")
        rows = cursor.fetchall()
        conn.commit()
        return_db_connection(conn)
        
        time_left = get_week_time_left()
        
        text = "♾ <b>НЕДЕЛЬНЫЙ РЕЙТИНГ БЕСКОНЕЧНЫХ ВОЛН (25+)</b>\n\n"
        text += f"⏳ До конца недели: {time_left}\n\n"
        text += "<b>🏅 НАГРАДЫ ПОБЕДИТЕЛЯМ:</b>\n"
        text += "🥇 1 место: 150к 💰 + Алмазный Супер\n"
        text += "🥈 2 место: 100к 💰 + Золотой Супер\n"
        text += "🥉 3 место: 50к 💰 + Супер\n\n"
        text += "<b>📊 ТЕКУЩИЙ РЕЙТИНГ:</b>\n"
        
        if not rows:
            text += "\n⚠️ Пока никто не достиг 25+ волн в бесконечном режиме!"
        else:
            for i, r in enumerate(rows, 1):
                safe_name = html.escape(r[0] if r[0] else "Unknown Operator")
                medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
                text += f"{medal} <b>{safe_name}</b> — {r[1]} 🌊\n"
            
        BOT.send_message(message.chat.id, text, parse_mode="HTML")
    except Exception as e:
        print(f"Ошибка вывода бесконечного лидерборда: {e}")
        try:
            BOT.send_message(message.chat.id, "❌ Не удалось загрузить рейтинг в данный момент.")
        except:
            pass

# --- БЕСКОНЕЧНЫЙ РЕЖИМ ---
active_endless_battles = {}

@BOT.message_handler(func=lambda m: m.text == "♾ Бесконечный")
def endless_mode_start(message):
    team = get_equipped_team(message.from_user.id)
    if not team:
        return BOT.send_message(message.chat.id, "❌ Боевой сектор пуст! Активируйте юнитов в Инвентаре.")
    
    user = get_user(message.from_user.id)
    
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("🚀 НАЧАТЬ БЕСКОНЕЧНЫЙ РЕЖИМ", callback_data="start_endless"))
    
    text = f"♾ **БЕСКОНЕЧНЫЙ РЕЖИМ**\n\n" \
           f"⚔️ Каждая волна: враги +150% HP и ATK\n" \
           f"👹 Каждые 10 волн: появляется БОСС (x100 HP, x25 ATK)\n" \
           f"🔄 После волны: +25% HP восстановление\n" \
           f"💰 Каждая волна: +50 золота\n" \
           f"🏆 Каждая волна: +3 кубка\n" \
           f"📈 Каждые 50 волн: +50 золота и +1 кубок за волну\n" \
           f"👥 Каждые 50 волн: +1 враг\n" \
           f"💀 Поражение: +50% от накопленных наград\n" \
           f"📊 В конце: золото и кубки суммируются за все волны\n\n" \
           f"🎖 Ваш рекорд: **{user['endless_waves']}** волн\n\n" \
           f"⚠️ Только игроки с 25+ волнами попадают в ТОП!"
    
    BOT.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "start_endless")
def start_endless_battle(callback):
    user = get_user(callback.from_user.id)
    team = get_equipped_team(callback.from_user.id)
    
    if not team:
        return BOT.answer_callback_query(callback.id, "❌ Боевой сектор пуст!", show_alert=True)
    
    player_max_hp = sum([c['hp'] for c in team])
    player_atk = sum([c['atk'] for c in team])
    player_atk_mult = 1 + user["mult_atk_lvl"] * 0.15
    final_player_atk = int(player_atk * player_atk_mult)
    
    msg = BOT.send_message(callback.message.chat.id, "♾ *Запуск бесконечного протокола...*")
    
    base_enemy_hp = 1000
    base_enemy_atk = 100
    
    battle_state = {
        "chat_id": msg.chat.id,
        "message_id": msg.message_id,
        "user_id": callback.from_user.id,
        "wave": 1,
        "player_hp": player_max_hp,
        "player_max_hp": player_max_hp,
        "final_player_atk": final_player_atk,
        "enemy_hp": base_enemy_hp,
        "enemy_max_hp": base_enemy_hp,
        "enemy_atk": base_enemy_atk,
        "base_enemy_hp": base_enemy_hp,
        "base_enemy_atk": base_enemy_atk,
        "current_enemy": 1,
        "total_enemies": 1,
        "hit_counter": 0,
        "total_gold_earned": 0,
        "total_trophies_earned": 0,
        "is_boss_wave": False,
        "gold_per_wave": 50,
        "trophies_per_wave": 3
    }
    
    active_endless_battles[f"endless_{msg.message_id}"] = battle_state
    process_endless_round(f"endless_{msg.message_id}")

def process_endless_round(battle_id):
    if battle_id not in active_endless_battles:
        return
    
    battle = active_endless_battles[battle_id]
    battle["hit_counter"] += 1
    
    damage = battle["final_player_atk"]
    has_ultra = False
    has_yaron = False
    for c in get_equipped_team(battle["user_id"]):
        if c["name"] == "Властелин Бездны":
            has_ultra = True
        elif c["name"] == "Цифровой Ярон":
            has_yaron = True
    
    if has_ultra and battle["hit_counter"] % 3 == 0:
        damage *= 10
    
    if battle.get("is_boss_wave", False) and has_yaron:
        damage *= 5
    
    if battle.get("is_boss_wave", False):
        battle["enemy_hp"] -= damage
        if battle["enemy_hp"] <= 0:
            battle["total_gold_earned"] += battle["gold_per_wave"]
            battle["total_trophies_earned"] += battle["trophies_per_wave"]
            
            heal_amount = int(battle["player_max_hp"] * 0.25)
            battle["player_hp"] = min(battle["player_hp"] + heal_amount, battle["player_max_hp"])
            
            battle["wave"] += 1
            battle["is_boss_wave"] = False
            battle["current_enemy"] = 1
            
            if battle["wave"] % 50 == 0:
                battle["total_enemies"] += 1
                battle["gold_per_wave"] += 50
                battle["trophies_per_wave"] += 1
            
            wave_num = battle["wave"]
            battle["enemy_max_hp"] = int(battle["base_enemy_hp"] * (1 + 1.5 * (wave_num - 1)))
            battle["enemy_hp"] = battle["enemy_max_hp"]
            battle["enemy_atk"] = int(battle["base_enemy_atk"] * (1 + 1.5 * (wave_num - 1)))
            
            update_endless_message(battle_id)
            threading.Timer(1.0, process_endless_round, args=[battle_id]).start()
            return
    else:
        battle["enemy_hp"] -= damage
        
        if battle["enemy_hp"] <= 0:
            battle["current_enemy"] += 1
            
            if battle["current_enemy"] > battle["total_enemies"]:
                battle["total_gold_earned"] += battle["gold_per_wave"]
                battle["total_trophies_earned"] += battle["trophies_per_wave"]
                
                heal_amount = int(battle["player_max_hp"] * 0.25)
                battle["player_hp"] = min(battle["player_hp"] + heal_amount, battle["player_max_hp"])
                
                battle["wave"] += 1
                wave_num = battle["wave"]
                
                if wave_num % 10 == 0:
                    battle["is_boss_wave"] = True
                    battle["current_enemy"] = 1
                    battle["enemy_max_hp"] = int(battle["base_enemy_hp"] * (1 + 1.5 * (wave_num - 1)) * 100)
                    battle["enemy_hp"] = battle["enemy_max_hp"]
                    battle["enemy_atk"] = int(battle["base_enemy_atk"] * (1 + 1.5 * (wave_num - 1)) * 25)
                else:
                    battle["is_boss_wave"] = False
                    battle["current_enemy"] = 1
                    
                    if wave_num % 50 == 0:
                        battle["total_enemies"] += 1
                        battle["gold_per_wave"] += 50
                        battle["trophies_per_wave"] += 1
                    
                    battle["enemy_max_hp"] = int(battle["base_enemy_hp"] * (1 + 1.5 * (wave_num - 1)))
                    battle["enemy_hp"] = battle["enemy_max_hp"]
                    battle["enemy_atk"] = int(battle["base_enemy_atk"] * (1 + 1.5 * (wave_num - 1)))
            else:
                battle["enemy_hp"] = battle["enemy_max_hp"]
                
            update_endless_message(battle_id)
            threading.Timer(1.0, process_endless_round, args=[battle_id]).start()
            return
    
    battle["player_hp"] -= battle["enemy_atk"]
    
    if battle["player_hp"] <= 0:
        finish_endless_defeat(battle_id)
        return
    
    update_endless_message(battle_id)
    threading.Timer(1.0, process_endless_round, args=[battle_id]).start()

def update_endless_message(battle_id):
    if battle_id not in active_endless_battles:
        return
    
    battle = active_endless_battles[battle_id]
    
    p_bar = generate_hp_bar(battle["player_hp"], battle["player_max_hp"])
    e_bar = generate_hp_bar(battle["enemy_hp"], battle["enemy_max_hp"])
    
    boss_indicator = "👹 **БОСС** " if battle.get("is_boss_wave", False) else ""
    
    text = f"♾ **БЕСКОНЕЧНЫЙ РЕЖИМ - ВОЛНА {battle['wave']}**\n"
    if battle.get("is_boss_wave", False):
        text += f"👑 **БОСС-ВОЛНА!**\n"
    text += f"\n🛡 **Защита отряда:** {battle['player_hp']}/{battle['player_max_hp']}\n{p_bar}\n\n"
    text += f"{boss_indicator}**Враг {battle['current_enemy']}/{battle['total_enemies']}:** {battle['enemy_hp']}/{battle['enemy_max_hp']} HP\n{e_bar}\n"
    text += f"⚔️ Урон врага: {battle['enemy_atk']}\n\n"
    text += f"💰 Накоплено золота: {battle['total_gold_earned']} 💰\n"
    text += f"🏆 Накоплено кубков: {battle['total_trophies_earned']} 🏆\n"
    text += f"📈 Награда за волну: {battle['gold_per_wave']}💰 +{battle['trophies_per_wave']}🏆"
    
    try:
        BOT.edit_message_text(
            chat_id=battle["chat_id"],
            message_id=battle["message_id"],
            text=text,
            parse_mode="Markdown"
        )
    except:
        pass

def finish_endless_defeat(battle_id):
    if battle_id not in active_endless_battles:
        return
    
    battle = active_endless_battles[battle_id]
    waves_completed = battle["wave"] - 1
    total_gold = battle["total_gold_earned"]
    total_trophies = battle["total_trophies_earned"]
    
    gold_mult = 1 + get_user(battle["user_id"])["mult_gold_lvl"] * 0.25
    final_gold = int(total_gold * gold_mult * 0.5)
    final_trophies = int(total_trophies * 0.5)
    
    update_user_stats(battle["user_id"], endless_waves=waves_completed, gold=final_gold, trophies=final_trophies)
    
    end_msg = f"💀 **БЕСКОНЕЧНЫЙ РЕЖИМ ЗАВЕРШЕН!**\n\n" \
              f"🌊 Пройдено волн: **{waves_completed}**\n" \
              f"💰 Получено золота: **{final_gold}** 💰 (x{gold_mult})\n" \
              f"🏆 Получено кубков: **{final_trophies}** 🏆\n\n" \
              f"🎖 {'Вы попали в ТОП!' if waves_completed >= 25 else 'Нужно 25+ волн для ТОПа'}"
    
    try:
        BOT.edit_message_text(
            chat_id=battle["chat_id"],
            message_id=battle["message_id"],
            text=end_msg,
            parse_mode="Markdown"
        )
    except:
        pass
    
    del active_endless_battles[battle_id]

# --- АСИНХРОННАЯ СИСТЕМА БОЯ ---
active_battles = {}

def start_dungeon_battle(chat_id, message_id, user_id, diff_key, team, user):
    if diff_key == "ultracrisis":
        diff = {
            "name": "УЛЬТРА-КРИЗИС 🌌",
            "mult": 75.0,
            "gold": (1500, 3000),
            "exp": 2500,
            "enemies": 10,
            "pass_exp": 3000,
            "no_cups": True
        }
    else:
        diff = DIFFICULTIES[diff_key]
        diff["pass_exp"] = 30
        diff["no_cups"] = False
    
    player_max_hp = sum([c['hp'] for c in team])
    player_hp = player_max_hp
    player_atk = sum([c['atk'] for c in team])
    
    player_atk_mult = 1 + user["mult_atk_lvl"] * 0.15
    final_player_atk = int(player_atk * player_atk_mult)
    
    base_enemy_hp = 200 + (user["trophies"] * 1.5)
    base_enemy_atk = 20 + (user["trophies"] * 0.25)
    
    enemy_max_hp = int(base_enemy_hp * diff["mult"])
    enemy_atk = int(base_enemy_atk * diff["mult"])
    
    total_enemies = diff["enemies"]
    
    battle_state = {
        "chat_id": chat_id,
        "message_id": message_id,
        "user_id": user_id,
        "player_hp": player_hp,
        "player_max_hp": player_max_hp,
        "final_player_atk": final_player_atk,
        "enemy_hp": enemy_max_hp,
        "enemy_max_hp": enemy_max_hp,
        "enemy_atk": enemy_atk,
        "current_enemy": 1,
        "total_enemies": total_enemies,
        "diff": diff,
        "diff_key": diff_key,
        "user": user,
        "hit_counter": 0
    }
    
    active_battles[message_id] = battle_state
    process_battle_round(message_id)

def process_battle_round(message_id):
    if message_id not in active_battles:
        return
    
    battle = active_battles[message_id]
    battle["hit_counter"] += 1
    
    damage = battle["final_player_atk"]
    
    has_ultra = False
    has_yaron = False
    for c in get_equipped_team(battle["user_id"]):
        if c["name"] == "Властелин Бездны":
            has_ultra = True
        elif c["name"] == "Цифровой Ярон":
            has_yaron = True
    
    if has_ultra and battle["hit_counter"] % 3 == 0:
        damage *= 10
    
    if battle["diff_key"] in ["boss", "admin_boss"]:
        if has_yaron:
            damage *= 5
    
    battle["enemy_hp"] -= damage
    
    if battle["enemy_hp"] <= 0:
        battle["current_enemy"] += 1
        
        if battle["current_enemy"] > battle["total_enemies"]:
            finish_battle_victory(message_id)
            return
        else:
            battle["enemy_max_hp"] = int(battle["enemy_max_hp"] * 1.15)
            battle["enemy_hp"] = battle["enemy_max_hp"]
            battle["enemy_atk"] = int(battle["enemy_atk"] * 1.15)
    else:
        battle["player_hp"] -= battle["enemy_atk"]
        
        if battle["player_hp"] <= 0:
            finish_battle_defeat(message_id)
            return
    
    p_bar = generate_hp_bar(battle["player_hp"], battle["player_max_hp"])
    e_bar = generate_hp_bar(battle["enemy_hp"], battle["enemy_max_hp"])
    
    ultra_text = ""
    if has_ultra and battle["hit_counter"] % 3 == 0:
        ultra_text = "\n💀 **ЯД АКТИВИРОВАН!** Урон x10!"
    
    battle_text = f"⚔️ **БОРЬБА В КАТАКОМБАХ ({battle['diff']['name']} - Враг {battle['current_enemy']}/{battle['total_enemies']})**\n\n" \
                  f"🛡 **Защита отряда:** {battle['player_hp']}/{battle['player_max_hp']}\n{p_bar}\n\n" \
                  f"👹 **Текущий противник:** {battle['enemy_hp']}/{battle['enemy_max_hp']} HP\n{e_bar}\n⚔️ Урон врага: {battle['enemy_atk']}{ultra_text}"
    
    try:
        BOT.edit_message_text(
            chat_id=battle["chat_id"],
            message_id=battle["message_id"],
            text=battle_text,
            parse_mode="Markdown"
        )
    except:
        pass
    
    threading.Timer(1.0, process_battle_round, args=[message_id]).start()

def finish_battle_victory(message_id):
    battle = active_battles[message_id]
    diff = battle["diff"]
    user = battle["user"]
    
    gold_mult = 1 + user["mult_gold_lvl"] * 0.25
    gold_rew = int(random.randint(diff["gold"][0], diff["gold"][1]) * gold_mult)
    
    if diff.get("no_cups", False):
        cups_rew = 0
    else:
        cups_rew = random.randint(15, 35)
    
    update_user_stats(battle["user_id"], gold=gold_rew, exp=diff["exp"], 
                     trophies=cups_rew, pass_exp=diff["pass_exp"])
    
    end_text = f"🎉 **Все угрозы ({battle['total_enemies']} шт.) успешно устранены!**\n" \
               f"💰 Награда модулей: +{gold_rew} золота (бонус учтен)\n"
    
    if cups_rew > 0:
        end_text += f"🏆 Влияние: +{cups_rew} кубков\n"
    else:
        end_text += f"⚠️ Влияние не начислено (особый режим)\n"
    
    end_text += f"⭐ Опыт пасса: +{diff['pass_exp']} Pass XP"
    
    try:
        BOT.edit_message_text(chat_id=battle["chat_id"], message_id=message_id, 
                            text=end_text, parse_mode="Markdown")
    except:
        pass
    
    del active_battles[message_id]

def finish_battle_defeat(message_id):
    battle = active_battles[message_id]
    
    loss_cups = -200 if battle["diff_key"] in ["ultracrisis", "admin_boss"] else -20
    update_user_stats(battle["user_id"], trophies=loss_cups)
    
    end_text = f"💀 **Критическое повреждение на {battle['current_enemy']}-м враге!** Терминал уничтожен. Изъято {loss_cups} кубков прогресса."
    
    try:
        BOT.edit_message_text(chat_id=battle["chat_id"], message_id=message_id, 
                            text=end_text, parse_mode="Markdown")
    except:
        pass
    
    del active_battles[message_id]

# --- ДАНЖ ---
@BOT.message_handler(func=lambda m: m.text == "🏰 Данж")
def dungeon_menu(message):
    team = get_equipped_team(message.from_user.id)
    if not team:
        return BOT.send_message(message.chat.id, "❌ Боевой сектор пуст! Активируйте юнитов в Инвентаре.")
    kb = types.InlineKeyboardMarkup(row_width=2)
    for key, diff in DIFFICULTIES.items():
        kb.add(types.InlineKeyboardButton(f"{diff['name']} (x{diff['mult']})", callback_data=f"dng_{key}"))
    
    # Добавляем ультра-кризис если включен
    if get_setting("ultra_mode", "0") == "1":
        kb.add(types.InlineKeyboardButton("🌌 УЛЬТРА-КРИЗИС 💀 (10 врагов)", callback_data="dng_ultracrisis"))
    
    # Добавляем админ-босс если включен
    if get_setting("admin_boss_mode", "0") == "1":
        kb.add(types.InlineKeyboardButton("👑 АДМИН-БОСС (x1000 HP)", callback_data="dng_admin_boss"))
    
    BOT.send_message(message.chat.id, "🏰 **Выберите уровень угрозы для рейда:**", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("dng_"))
def fight_dungeon(callback):
    diff_key = callback.data.split("_")[1]
    user = get_user(callback.from_user.id)
    team = get_equipped_team(callback.from_user.id)
    if not team: return
    
    if diff_key == "admin_boss":
        # Специальный обработчик для админ-босса
        diff = {
            "name": "👑 АДМИН-БОСС",
            "mult": 1000.0,
            "gold": (50000, 100000),
            "exp": 50000,
            "enemies": 1,
            "pass_exp": 10000,
            "no_cups": True
        }
        msg = BOT.send_message(callback.message.chat.id, "👑 *Активация протокола АДМИН-БОСС...*")
        start_special_boss_battle(msg.chat.id, msg.message_id, callback.from_user.id, diff, team, user, "admin_boss")
        return
    
    msg = BOT.send_message(callback.message.chat.id, "⚔️ *Инициализация симуляции боя...*")
    start_dungeon_battle(msg.chat.id, msg.message_id, callback.from_user.id, diff_key, team, user)

def start_special_boss_battle(chat_id, message_id, user_id, diff, team, user, diff_key):
    player_max_hp = sum([c['hp'] for c in team])
    player_hp = player_max_hp
    player_atk = sum([c['atk'] for c in team])
    
    player_atk_mult = 1 + user["mult_atk_lvl"] * 0.15
    final_player_atk = int(player_atk * player_atk_mult)
    
    base_enemy_hp = 200 + (user["trophies"] * 1.5)
    base_enemy_atk = 20 + (user["trophies"] * 0.25)
    
    enemy_max_hp = int(base_enemy_hp * diff["mult"])
    enemy_atk = int(base_enemy_atk * diff["mult"])
    
    total_enemies = diff["enemies"]
    
    battle_state = {
        "chat_id": chat_id,
        "message_id": message_id,
        "user_id": user_id,
        "player_hp": player_hp,
        "player_max_hp": player_max_hp,
        "final_player_atk": final_player_atk,
        "enemy_hp": enemy_max_hp,
        "enemy_max_hp": enemy_max_hp,
        "enemy_atk": enemy_atk,
        "current_enemy": 1,
        "total_enemies": total_enemies,
        "diff": diff,
        "diff_key": diff_key,
        "user": user,
        "hit_counter": 0
    }
    
    active_battles[message_id] = battle_state
    process_battle_round(message_id)

# --- БОСС ФАЙТ ---
@BOT.message_handler(func=lambda m: m.text == "👹 Босс Файт")
def boss_fight(message):
    user = get_user(message.from_user.id)
    team = get_equipped_team(message.from_user.id)
    if not team: 
        return BOT.send_message(message.chat.id, "❌ Сформируйте команду в инвентаре!")
    
    if time.time() - user["last_boss"] < 3600:
        rem = int(3600 - (time.time() - user["last_boss"]))
        return BOT.send_message(message.chat.id, f"⏳ До сборки нового Босса осталось: {rem // 60} мин.")
    
    start_boss_fight(message.chat.id, message.from_user.id, user, team, "boss")

def start_boss_fight(chat_id, user_id, user, team, boss_type="boss"):
    player_max_hp = sum([c['hp'] for c in team])
    player_hp = player_max_hp
    player_atk = sum([c['atk'] for c in team])
    
    player_atk_mult = 1 + user["mult_atk_lvl"] * 0.15
    final_player_atk = int(player_atk * player_atk_mult)
    
    if boss_type == "admin_boss":
        boss_max_hp = int(player_max_hp * 1350)
        boss_atk = int(player_atk * 23)
        boss_name = "👑 АДМИН-БОСС"
    else:
        boss_max_hp = int(player_max_hp * 1.35)
        boss_atk = int(player_atk * 0.23)
        if boss_atk < 5: boss_atk = 5
        boss_name = "Главный Архитектор"
    
    boss_hp = boss_max_hp
    
    msg = BOT.send_message(chat_id, "🌋 *Выгрузка на платформу Платформы...*")
    
    boss_battle = {
        "chat_id": msg.chat.id,
        "message_id": msg.message_id,
        "user_id": user_id,
        "player_hp": player_hp,
        "player_max_hp": player_max_hp,
        "final_player_atk": final_player_atk,
        "boss_hp": boss_hp,
        "boss_max_hp": boss_max_hp,
        "boss_atk": boss_atk,
        "user": user,
        "hit_counter": 0,
        "diff_key": boss_type,
        "diff": {"name": boss_name, "gold": (0, 0), "exp": 0, "pass_exp": 0, "no_cups": True}
    }
    
    active_battles[f"boss_{msg.message_id}"] = boss_battle
    process_boss_round(f"boss_{msg.message_id}")

def process_boss_round(battle_id):
    if battle_id not in active_battles:
        return
    
    battle = active_battles[battle_id]
    battle["hit_counter"] += 1
    
    damage = battle["final_player_atk"]
    
    has_ultra = False
    has_yaron = False
    for c in get_equipped_team(battle["user_id"]):
        if c["name"] == "Властелин Бездны":
            has_ultra = True
        elif c["name"] == "Цифровой Ярон":
            has_yaron = True
    
    if has_ultra and battle["hit_counter"] % 3 == 0:
        damage *= 10
    
    if has_yaron:
        damage *= 5
    
    battle["boss_hp"] -= damage
    
    if battle["boss_hp"] <= 0:
        finish_boss_victory(battle_id)
        return
    
    battle["player_hp"] -= battle["boss_atk"]
    
    if battle["player_hp"] <= 0:
        finish_boss_defeat(battle_id)
        return
    
    p_bar = generate_hp_bar(battle["player_hp"], battle["player_max_hp"])
    b_bar = generate_hp_bar(battle["boss_hp"], battle["boss_max_hp"])
    
    ultra_text = ""
    if has_ultra and battle["hit_counter"] % 3 == 0:
        ultra_text = "\n💀 **ЯД АКТИВИРОВАН!** Урон x10!"
    if has_yaron:
        ultra_text += "\n👑 **АБСОЛЮТНЫЙ ДОМИНИОН!** Урон x5 против босса!"
    
    battle_text = f"👹 **{battle['diff']['name']}**\n\n" \
                  f"🛡 **Прочность отряда:** {battle['player_hp']}/{battle['player_max_hp']}\n{p_bar}\n\n" \
                  f"🔥 **Босс:** {battle['boss_hp']}/{battle['boss_max_hp']} HP\n{b_bar}\n⚔️ Атака: {battle['boss_atk']}{ultra_text}"
    
    try:
        BOT.edit_message_text(
            chat_id=battle["chat_id"],
            message_id=battle["message_id"],
            text=battle_text,
            parse_mode="Markdown"
        )
    except:
        pass
    
    threading.Timer(1.0, process_boss_round, args=[battle_id]).start()

def finish_boss_victory(battle_id):
    battle = active_battles[battle_id]
    user = battle["user"]
    
    gold_mult = 1 + user["mult_gold_lvl"] * 0.25
    
    if battle["diff_key"] == "admin_boss":
        final_boss_gold = int(100000 * gold_mult)
        cups_rew = 1000
    else:
        final_boss_gold = int(500 * gold_mult)
        cups_rew = 80
        update_user_stats(battle["user_id"], last_boss=time.time())
    
    update_user_stats(battle["user_id"], gold=final_boss_gold, trophies=cups_rew, pass_exp=75 if battle["diff_key"] != "admin_boss" else 10000)
    
    end_msg = f"🏆 **{battle['diff']['name']} ПОВЕРЖЕН!**\n\n💰 Награда золотом: +{final_boss_gold}\n🏆 Кубки: +{cups_rew}\n🎫 Опыт пасса: +{'75' if battle['diff_key'] != 'admin_boss' else '10000'} Pass XP"
    
    try:
        BOT.edit_message_text(chat_id=battle["chat_id"], message_id=battle["message_id"], 
                            text=end_msg, parse_mode="Markdown")
    except:
        pass
    
    del active_battles[battle_id]

def finish_boss_defeat(battle_id):
    battle = active_battles[battle_id]
    
    if battle["diff_key"] != "admin_boss":
        update_user_stats(battle["user_id"], last_boss=time.time())
    
    end_msg = "💥 **Сбой ядра!** Босс уничтожил ваши данные."
    
    try:
        BOT.edit_message_text(chat_id=battle["chat_id"], message_id=battle["message_id"], 
                            text=end_msg, parse_mode="Markdown")
    except:
        pass
    
    del active_battles[battle_id]

# --- АДМИН ПАНЕЛЬ ---
@BOT.message_handler(func=lambda m: m.text == "👑 Админ Панель" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_panel(message):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        "⚙️ Ресурсы",
        "🔮 Удача",
        "🌌 Ультра-Кризис",
        "👑 Админ-Босс",
        "⏰ Босс Таймер",
        "🃏 Галерея",
        "🏆 Сброс Топа",
        "📢 Сообщение",
        "🚨 Сброс Профиля",
        "⬅️ Назад"
    )
    BOT.send_message(message.chat.id, "👑 **Панель Администратора**\nВыберите действие:", reply_markup=kb)

@BOT.message_handler(func=lambda m: m.text == "⬅️ Назад" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_back_to_main(message):
    BOT.send_message(message.chat.id, "⬅️ Возврат в главное меню", reply_markup=main_keyboard(message.from_user.id))

# --- АДМИН: РЕСУРСЫ ---
@BOT.message_handler(func=lambda m: m.text == "⚙️ Ресурсы" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_resource_main(message):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("👤 Золото -> Одному игроку", callback_data="wizard_gold_start"),
        types.InlineKeyboardButton("👤 Кубки -> Одному игроку", callback_data="wizard_cups_start"),
        types.InlineKeyboardButton("📢 Раздать Золото ВСЕМ игрокам", callback_data="wizard_gold_all_start"),
        types.InlineKeyboardButton("📢 Раздать Кубки ВСЕМ игрокам", callback_data="wizard_cups_all_start")
    )
    BOT.send_message(message.chat.id, "🎛 **Управление ресурсами**", reply_markup=kb)

# --- АДМИН: УДАЧА ---
@BOT.message_handler(func=lambda m: m.text == "🔮 Удача" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_luck(message):
    luck = get_setting("luck_multiplier", "1.0")
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("⚙️ Задать значение", callback_data="luck_set_start"),
        types.InlineKeyboardButton("🔄 Сбросить (1.0x)", callback_data="luck_reset_to_default")
    )
    BOT.send_message(message.chat.id, f"🔮 **Управление Удачей**\n\nТекущая удача: **{luck}x**", reply_markup=kb)

# --- АДМИН: УЛЬТРА-КРИЗИС ---
@BOT.message_handler(func=lambda m: m.text == "🌌 Ультра-Кризис" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_ultra(message):
    state = get_setting("ultra_mode", "0")
    status_lbl = "🟢 АКТИВИРОВАН" if state == "1" else "🔴 ВЫКЛЮЧЕН"
    
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🟢 Включить", callback_data="ultra_on"),
        types.InlineKeyboardButton("🔴 Выключить", callback_data="ultra_off")
    )
    BOT.send_message(message.chat.id, f"🌌 **Режим Ультра-Кризис**\n\nСостояние: **{status_lbl}**\n\nПри включении появляется в данжах.", reply_markup=kb)

# --- АДМИН: АДМИН-БОСС ---
@BOT.message_handler(func=lambda m: m.text == "👑 Админ-Босс" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_boss_mode(message):
    state = get_setting("admin_boss_mode", "0")
    status_lbl = "🟢 АКТИВИРОВАН" if state == "1" else "🔴 ВЫКЛЮЧЕН"
    
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🟢 Включить", callback_data="admin_boss_on"),
        types.InlineKeyboardButton("🔴 Выключить", callback_data="admin_boss_off")
    )
    BOT.send_message(message.chat.id, f"👑 **Режим АДМИН-БОСС**\n\nСостояние: **{status_lbl}**\n\nПри включении появляется в данжах.\n⚔️ x1000 HP, x100 ATK\n💰 Награда: 50k-100k золота, 1000 кубков", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "admin_boss_on" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def admin_boss_on(callback):
    set_setting("admin_boss_mode", "1")
    BOT.answer_callback_query(callback.id, "👑 Админ-Босс включен!", show_alert=True)
    notify_all_players("👑 **АКТИВИРОВАН РЕЖИМ АДМИН-БОССА!**\nx1000 HP, x100 ATK! 💀⚔️")

@BOT.callback_query_handler(func=lambda c: c.data == "admin_boss_off" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def admin_boss_off(callback):
    set_setting("admin_boss_mode", "0")
    BOT.answer_callback_query(callback.id, "👑 Админ-Босс выключен.", show_alert=True)
    notify_all_players("👑 **Режим Админ-Босса отключен.**")

# --- АДМИН: БОСС ТАЙМЕР ---
@BOT.message_handler(func=lambda m: m.text == "⏰ Босс Таймер" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_boss_timer(message):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("🕒 Сбросить СВОЙ таймер", callback_data="boss_reset_self"),
        types.InlineKeyboardButton("👤 Сбросить таймер игроку", callback_data="boss_reset_player_start"),
        types.InlineKeyboardButton("🌍 Сбросить ВСЕМ игрокам", callback_data="boss_reset_all")
    )
    BOT.send_message(message.chat.id, "⏰ **Управление таймером Босса**", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data == "boss_reset_all" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def boss_reset_all(callback):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET last_boss = '0'")
    conn.commit()
    return_db_connection(conn)
    BOT.answer_callback_query(callback.id, "✅ Таймер Босса сброшен у ВСЕХ игроков!", show_alert=True)
    notify_all_players("⏰ **Администратор сбросил таймер Босса!**\nТеперь все могут сразиться с Боссом! 🚀")

# --- АДМИН: ГАЛЕРЕЯ ---
@BOT.message_handler(func=lambda m: m.text == "🃏 Галерея" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_gallery(message):
    render_admin_gallery_page(message, 0)

def render_admin_gallery_page(message, page):
    units_per_page = 8
    
    start_idx = page * units_per_page
    end_idx = start_idx + units_per_page
    current_page_units = UNITS_LIST[start_idx:end_idx]
    
    total_pages = (len(UNITS_LIST) + units_per_page - 1) // units_per_page
    kb = types.InlineKeyboardMarkup(row_width=1)
    
    for unit_name in current_page_units:
        unit_info = UNIQUE_UNITS[unit_name]
        color = RARITY_COLORS.get(unit_info['rarity'], '')
        kb.add(types.InlineKeyboardButton(f"✨ {color} [{unit_info['rarity']}] {unit_name}", 
                                         callback_data=f"give_exact_u_{UNITS_LIST.index(unit_name)}"))
    
    nav_row = []
    if page > 0:
        nav_row.append(types.InlineKeyboardButton("⬅️ Назад", callback_data=f"adm_gal_page_{page-1}"))
    nav_row.append(types.InlineKeyboardButton(f"Стр. {page+1}/{total_pages}", callback_data="void_click"))
    if end_idx < len(UNITS_LIST):
        nav_row.append(types.InlineKeyboardButton("Вперед ➡️", callback_data=f"adm_gal_page_{page+1}"))
    
    kb.row(*nav_row)
    
    BOT.send_message(message.chat.id, f"🃏 **Галерея моделей (Всего: {len(UNITS_LIST)})**\nКликните для зачисления:", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("adm_gal_page_") and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def admin_gallery_page_cb(callback):
    page = int(callback.data.split("_")[3])
    try: BOT.delete_message(callback.message.chat.id, callback.message.message_id)
    except: pass
    render_admin_gallery_page(callback.message, page)

# --- АДМИН: СБРОС ТОПА ---
@BOT.message_handler(func=lambda m: m.text == "🏆 Сброс Топа" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_reset_top(message):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("🏆 Сбросить лидерборд", callback_data="adm_reset_leaderboard"))
    BOT.send_message(message.chat.id, "🏆 **Сброс рейтингов**\nНаграды будут выданы победителям!", reply_markup=kb)

# --- АДМИН: СООБЩЕНИЕ ---
@BOT.message_handler(func=lambda m: m.text == "📢 Сообщение" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_message(message):
    msg = BOT.send_message(message.chat.id, "📢 Введите текст глобального сообщения:")
    BOT.register_next_step_handler(msg, admin_global_msg_send)

# --- АДМИН: СБРОС ПРОФИЛЯ ---
@BOT.message_handler(func=lambda m: m.text == "🚨 Сброс Профиля" and (m.from_user.id == ADMIN_ID or m.from_user.id == ADMIN_ID_2))
def admin_reset_profile(message):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("🚨 ПОЛНЫЙ СБРОС МОЕГО ПРОФИЛЯ", callback_data="adm_full_reset_self"))
    BOT.send_message(message.chat.id, "⚠️ **ВНИМАНИЕ!**\nЭто действие удалит ВСЕХ юнитов и сбросит прогресс!", reply_markup=kb)

# --- ОСТАЛЬНЫЕ АДМИН КОЛБЭКИ ---
@BOT.callback_query_handler(func=lambda c: c.data == "adm_reset_leaderboard" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def admin_reset_leaderboard_cb(callback):
    reset_leaderboard()
    BOT.answer_callback_query(callback.id, "🏆 Лидерборд сброшен! Награды выданы.", show_alert=True)

@BOT.callback_query_handler(func=lambda c: c.data == "boss_reset_self" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def boss_reset_self_cb(callback):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET last_boss = '0' WHERE user_id = ?", (callback.from_user.id,))
    conn.commit()
    return_db_connection(conn)
    clear_user_cache(callback.from_user.id)
    BOT.answer_callback_query(callback.id, "✅ Ваш кулдаун босса сброшен!", show_alert=True)

@BOT.callback_query_handler(func=lambda c: c.data == "boss_reset_player_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def boss_reset_player_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "👤 Введите Telegram ID игрока или напишите 'я':")
    BOT.register_next_step_handler(msg, boss_reset_player_finalize)

def boss_reset_player_finalize(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        if message.text.lower() == "я":
            player_id = message.from_user.id
        else:
            player_id = int(message.text)
        get_user(player_id)
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET last_boss = '0' WHERE user_id = ?", (player_id,))
        conn.commit()
        return_db_connection(conn)
        clear_user_cache(player_id)
        BOT.send_message(message.chat.id, f"✅ Таймер Босса у игрока `{player_id}` сброшен!")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат ID.")

@BOT.callback_query_handler(func=lambda c: c.data == "luck_reset_to_default" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def luck_reset_to_default_cb(callback):
    set_setting("luck_multiplier", "1.0")
    BOT.answer_callback_query(callback.id, "✅ Удача сброшена до 1.0x!", show_alert=True)
    notify_all_players("🔮 **Системный множитель Удачи сброшен до 1.0x!** ⚙️")

@BOT.callback_query_handler(func=lambda c: c.data == "luck_set_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def luck_set_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "🔮 Введите коэффициент удачи (например, `5` или `12.5`):")
    BOT.register_next_step_handler(msg, luck_set_finalize)

def luck_set_finalize(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        val = float(message.text)
        if val <= 0:
            return BOT.send_message(message.chat.id, "❌ Коэффициент должен быть больше нуля!")
        set_setting("luck_multiplier", str(val))
        BOT.send_message(message.chat.id, f"✅ Удача обновлена: **{val}x**!")
        notify_all_players(f"🔮 **Удача призыва изменена на {val}x!** 🚀")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат.")

@BOT.callback_query_handler(func=lambda c: c.data == "ultra_on" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def ultra_on_cb(callback):
    set_setting("ultra_mode", "1")
    BOT.answer_callback_query(callback.id, "🌌 Ультра-Кризис включен!", show_alert=True)
    notify_all_players("🌌 **АКТИВИРОВАН РЕЖИМ УЛЬТРА-КРИЗИСА!**\n10 врагов, каждый сильнее на 15%! 💀")

@BOT.callback_query_handler(func=lambda c: c.data == "ultra_off" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def ultra_off_cb(callback):
    set_setting("ultra_mode", "0")
    BOT.answer_callback_query(callback.id, "🌌 Ультра-Кризис выключен.", show_alert=True)
    notify_all_players("🌌 **Режим Ультра-Кризиса отключен.**")

@BOT.callback_query_handler(func=lambda c: c.data.startswith("give_exact_u_") and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def process_give_exact_unit_cb(callback):
    u_idx = int(callback.data.split("_")[3])
    unit_name = UNITS_LIST[u_idx]
    
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("Обычный", callback_data=f"give_var_обычный_{u_idx}"),
        types.InlineKeyboardButton("⭐ Золотой (+15%)", callback_data=f"give_var_золотой_{u_idx}"),
        types.InlineKeyboardButton("💎 Алмазный (+40%)", callback_data=f"give_var_алмазный_{u_idx}")
    )
    BOT.send_message(callback.message.chat.id, f"Выберите вариант для {unit_name}:", reply_markup=kb)

@BOT.callback_query_handler(func=lambda c: c.data.startswith("give_var_") and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def process_give_unit_var_cb(callback):
    parts = callback.data.split("_")
    variant = parts[2]
    u_idx = int(parts[3])
    unit_name = UNITS_LIST[u_idx]
    unit_data = UNIQUE_UNITS[unit_name]
    
    mult = UNIT_VARIANTS[variant]["mult"]
    hp = int(unit_data["hp"] * mult)
    atk = int(unit_data["atk"] * mult)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO inventory (user_id, card_name, rarity, level, hp, atk, variant) VALUES (?, ?, ?, 1, ?, ?, ?)",
                   (callback.from_user.id, unit_name, unit_data["rarity"], hp, atk, variant))
    conn.commit()
    return_db_connection(conn)
    
    consolidate_inventory(callback.from_user.id)
    
    variant_label = UNIT_VARIANTS[variant]["label"]
    BOT.answer_callback_query(callback.id, f"✅ Зачислено: {unit_name} [{variant_label}] Ур.1", show_alert=True)

@BOT.callback_query_handler(func=lambda c: c.data == "adm_full_reset_self" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def admin_reset_self_cb(callback):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM inventory WHERE user_id = ?", (callback.from_user.id,))
    cursor.execute("UPDATE users SET gold = 500, exp = 0, trophies = 0, pass_exp = 0, pass_lvl = 1, slots_unlocked = 3, mult_gold_lvl = 0, mult_atk_lvl = 0, endless_waves = 0 WHERE user_id = ?", (callback.from_user.id,))
    conn.commit()
    return_db_connection(conn)
    
    clear_user_cache(callback.from_user.id)
    BOT.answer_callback_query(callback.id, "🚨 Профиль полностью сброшен!", show_alert=True)

# --- ОСТАЛЬНЫЕ АДМИН КОЛБЭКИ ДЛЯ РЕСУРСОВ ---
@BOT.callback_query_handler(func=lambda c: c.data == "wizard_gold_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def gold_wizard_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "💰 Введите Telegram ID игрока или напишите 'я':")
    BOT.register_next_step_handler(msg, gold_wizard_step2)

def gold_wizard_step2(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        if message.text.lower() == "я":
            player_id = message.from_user.id
        else:
            player_id = int(message.text)
        get_user(player_id)
        msg = BOT.send_message(message.chat.id, f"💰 Введите количество золота для игрока {player_id}:")
        BOT.register_next_step_handler(msg, gold_wizard_finalize, player_id)
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат ID.")

def gold_wizard_finalize(message, player_id):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        val = int(message.text)
        update_user_stats(player_id, gold=val)
        BOT.send_message(message.chat.id, f"✅ Игроку `{player_id}` выдано {val} золота!")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат числа.")

@BOT.callback_query_handler(func=lambda c: c.data == "wizard_cups_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def cups_wizard_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "🏆 Введите Telegram ID игрока или напишите 'я':")
    BOT.register_next_step_handler(msg, cups_wizard_step2)

def cups_wizard_step2(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        if message.text.lower() == "я":
            player_id = message.from_user.id
        else:
            player_id = int(message.text)
        get_user(player_id)
        msg = BOT.send_message(message.chat.id, f"🏆 Введите количество кубков для игрока {player_id}:")
        BOT.register_next_step_handler(msg, cups_wizard_finalize, player_id)
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат ID.")

def cups_wizard_finalize(message, player_id):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        val = int(message.text)
        update_user_stats(player_id, trophies=val)
        BOT.send_message(message.chat.id, f"✅ Игроку `{player_id}` выдано {val} кубков!")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат числа.")

@BOT.callback_query_handler(func=lambda c: c.data == "wizard_gold_all_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def gold_all_wizard_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "💰 Введите количество золота для ВСЕХ игроков:")
    BOT.register_next_step_handler(msg, gold_all_wizard_finalize)

def gold_all_wizard_finalize(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        val = int(message.text)
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET gold = gold + ?", (val,))
        conn.commit()
        return_db_connection(conn)
        BOT.send_message(message.chat.id, f"✅ Всем игрокам выдано {val} золота!")
        notify_all_players(f"💰 **Администратор выдал всем {val} золота!**")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат числа.")

@BOT.callback_query_handler(func=lambda c: c.data == "wizard_cups_all_start" and (c.from_user.id == ADMIN_ID or c.from_user.id == ADMIN_ID_2))
def cups_all_wizard_start_cb(callback):
    msg = BOT.send_message(callback.message.chat.id, "🏆 Введите количество кубков для ВСЕХ игроков:")
    BOT.register_next_step_handler(msg, cups_all_wizard_finalize)

def cups_all_wizard_finalize(message):
    if message.from_user.id != ADMIN_ID and message.from_user.id != ADMIN_ID_2:
        return
    try:
        val = int(message.text)
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET trophies = trophies + ?", (val,))
        conn.commit()
        return_db_connection(conn)
        BOT.send_message(message.chat.id, f"✅ Всем игрокам выдано {val} кубков!")
        notify_all_players(f"🏆 **Администратор выдал всем {val} кубков!**")
    except ValueError:
        BOT.send_message(message.chat.id, "❌ Неверный формат числа.")

# --- ОСТАЛЬНЫЕ КОЛБЭКИ ---
@BOT.callback_query_handler(func=lambda c: c.data == "void_click")
def void_click(callback):
    BOT.answer_callback_query(callback.id)

# --- ЗАПУСК БОТА ---
if __name__ == '__main__':
    init_db()
    init_leaderboard()
    print("=== [СЕРВЕР КИБЕР-БОТА ЗАПУЩЕН] ===")
    print(f"=== [АДМИНЫ: {ADMIN_ID} и {ADMIN_ID_2}] ===")
    print("=== [САЙ-ФАЙ АД: СЕЗОН 1] ===")
    print("=== [ЦВЕТА ДЛЯ РЕДКОСТЕЙ ДОБАВЛЕНЫ] ===")
    print("=== [АДМИН-БОСС: РЕЖИМ ВКЛ/ВЫКЛ] ===")
    print("=== [СБРОС ТАЙМЕРА ВСЕМ ИГРОКАМ] ===")
    print("=== [АДМИН ПАНЕЛЬ ВМЕСТО ГЛАВНОГО МЕНЮ] ===")
    BOT.infinity_polling()
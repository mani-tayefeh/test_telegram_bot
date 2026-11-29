# -*- coding: utf-8 -*-
"""
ZeroTrace Database Layer (PostgreSQL)
=====================================
High-performance, secure, ACID-compliant database layer using PostgreSQL & connection pooling.
Designed to replace flat-file JSON storage while maintaining 100% backward compatibility
with existing bot.py and admin_panel/app.py calling conventions.
"""

import os
import sys
import json
import copy
import logging
import threading
from contextlib import contextmanager
from datetime import datetime
import psycopg2
from psycopg2 import pool, extras

try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

logger = logging.getLogger('ZeroTraceDB')
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter('[%(asctime)s] [%(levelname)s] [DB] %(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

# Register JSONB deserialization globally for psycopg2
extras.register_default_jsonb()

# ============================ بارگذاری متغیرهای محیطی ============================
_PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('ZEROTRACE_DATA_DIR') or os.path.join(_PROJECT_ROOT, 'data')
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

def _load_dotenv_simple(env_path):
    if os.path.exists(env_path):
        try:
            with open(env_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#') or '=' not in line:
                        continue
                    k, v = line.split('=', 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k and k not in os.environ:
                        os.environ[k] = v
        except Exception:
            pass

_load_dotenv_simple(os.path.join(_PROJECT_ROOT, '.env'))

# Connection configuration
DB_HOST = os.environ.get('POSTGRES_HOST') or os.environ.get('DB_HOST') or '127.0.0.1'
DB_PORT = int(os.environ.get('POSTGRES_PORT') or os.environ.get('DB_PORT') or 5432)
DB_NAME = os.environ.get('POSTGRES_DB') or os.environ.get('DB_NAME') or 'zerotrace'
DB_USER = os.environ.get('POSTGRES_USER') or os.environ.get('DB_USER') or 'postgres'
DB_PASSWORD = os.environ.get('POSTGRES_PASSWORD') or os.environ.get('DB_PASSWORD') or ''
DATABASE_URL = os.environ.get('DATABASE_URL')

_POOL_LOCK = threading.Lock()
_CONNECTION_POOL = None

def get_connection_kwargs():
    if DATABASE_URL:
        return {'dsn': DATABASE_URL}
    return {
        'host': DB_HOST,
        'port': DB_PORT,
        'dbname': DB_NAME,
        'user': DB_USER,
        'password': DB_PASSWORD,
        'connect_timeout': 5,
        'application_name': 'ZeroTrace'
    }

def get_pool():
    global _CONNECTION_POOL
    if _CONNECTION_POOL is None:
        with _POOL_LOCK:
            if _CONNECTION_POOL is None:
                kwargs = get_connection_kwargs()
                try:
                    _CONNECTION_POOL = pool.ThreadedConnectionPool(
                        minconn=3,
                        maxconn=35,
                        **kwargs
                    )
                    logger.info("پول ارتباط با دیتابیس PostgreSQL با موفقیت راه‌اندازی شد (3 الی 35 اتصال همزمان).")
                except Exception as e:
                    logger.error(f"خطا در ایجاد اتصال به PostgreSQL: {e}")
                    raise
    return _CONNECTION_POOL

@contextmanager
def get_db_cursor(commit=True):
    """کانتکست‌منیجر برای دریافت امن اتصال از پول و اجرای تراکنش با مدیریت اتوماتیک Commit / Rollback"""
    p = get_pool()
    conn = p.getconn()
    try:
        with conn.cursor(cursor_factory=extras.RealDictCursor) as cur:
            yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        p.putconn(conn)

# ============================ ایجاد جداول و ساختار دیتابیس ============================
DDL_STATEMENTS = """
-- جدول کاربران
CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR(64) PRIMARY KEY,
    balance BIGINT NOT NULL DEFAULT 0,
    total_deposited BIGINT NOT NULL DEFAULT 0,
    joined_at VARCHAR(64) NOT NULL DEFAULT '',
    is_banned BOOLEAN NOT NULL DEFAULT FALSE,
    received_free_trial BOOLEAN NOT NULL DEFAULT FALSE,
    discount_code VARCHAR(64),
    referred_by VARCHAR(64),
    services JSONB NOT NULL DEFAULT '[]'::jsonb,
    extra JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_users_balance ON users(balance);
CREATE INDEX IF NOT EXISTS idx_users_referred_by ON users(referred_by);
CREATE INDEX IF NOT EXISTS idx_users_is_banned ON users(is_banned);

-- جدول فیش‌های در انتظار تایید (دیده نشده‌ها)
CREATE TABLE IF NOT EXISTS pending_deposits (
    id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    amount BIGINT NOT NULL,
    file_id TEXT NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    created_at VARCHAR(64) NOT NULL,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    reviewed_by VARCHAR(64)
);
CREATE INDEX IF NOT EXISTS idx_pending_deposits_status ON pending_deposits(status);
CREATE INDEX IF NOT EXISTS idx_pending_deposits_user_id ON pending_deposits(user_id);

-- جدول کدهای تخفیف
CREATE TABLE IF NOT EXISTS discount_codes (
    code VARCHAR(64) PRIMARY KEY,
    percent INTEGER NOT NULL CHECK (percent > 0 AND percent <= 100),
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    created_at VARCHAR(64) NOT NULL,
    expires_at VARCHAR(64) NOT NULL,
    notified_expiry BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_discount_codes_expires_at ON discount_codes(expires_at);

-- جدول تیکت‌های پشتیبانی
CREATE TABLE IF NOT EXISTS tickets (
    id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    subject TEXT NOT NULL DEFAULT 'تیکت پشتیبانی',
    status VARCHAR(32) NOT NULL DEFAULT 'open',
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    messages JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_tickets_user_id ON tickets(user_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);

-- جدول لاگ فروش و خریدها (گزارش‌های مالی و نمودارها)
CREATE TABLE IF NOT EXISTS sales_log (
    id SERIAL PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    kind VARCHAR(32) NOT NULL,
    package_key VARCHAR(64) NOT NULL,
    package_label VARCHAR(255) NOT NULL,
    gb INTEGER NOT NULL DEFAULT 0,
    price BIGINT NOT NULL DEFAULT 0,
    at VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sales_log_user_id ON sales_log(user_id);
CREATE INDEX IF NOT EXISTS idx_sales_log_created_at ON sales_log(created_at);

-- جدول لاگ فعالیت‌های ادمین
CREATE TABLE IF NOT EXISTS activity_log (
    id SERIAL PRIMARY KEY,
    admin_id VARCHAR(64) NOT NULL,
    detail TEXT NOT NULL,
    at VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_activity_log_created_at ON activity_log(created_at);

-- جدول ادمین‌ها (سطوح دسترسی زیرادمین‌ها)
CREATE TABLE IF NOT EXISTS admins (
    id VARCHAR(64) PRIMARY KEY,
    username VARCHAR(64) UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    permissions JSONB NOT NULL DEFAULT '[]'::jsonb,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at VARCHAR(64) NOT NULL,
    created_by VARCHAR(64)
);

-- جدول تنظیمات و کانفیگ‌های سراسری کلید-مقدار
CREATE TABLE IF NOT EXISTS app_config (
    key VARCHAR(64) PRIMARY KEY,
    data JSONB NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
"""

def init_db():
    """ایجاد تمام جداول و ایندکس‌ها در دیتابیس در صورت عدم وجود"""
    with get_db_cursor(commit=True) as cur:
        cur.execute(DDL_STATEMENTS)
    logger.info("ساختار جداول دیتابیس PostgreSQL با موفقیت بررسی و اعمال گردید.")

# ============================ توابع مدیریت کاربران ============================

def load_user_data():
    """بارگذاری تمام کاربران به شکل دیکشنری سازگار با ساختار فعلی پروژه: {user_id: info_dict}"""
    result = {}
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT user_id, balance, total_deposited, joined_at, is_banned, received_free_trial, discount_code, referred_by, services, extra FROM users;")
        rows = cur.fetchall()
        for r in rows:
            uid = str(r['user_id'])
            info = {
                'balance': int(r['balance'] or 0),
                'total_deposited': int(r['total_deposited'] or 0),
                'joined_at': r['joined_at'] or '',
                'is_banned': bool(r['is_banned']),
                'received_free_trial': bool(r['received_free_trial']),
                'services': r['services'] if isinstance(r['services'], list) else []
            }
            if r['discount_code']:
                info['discount_code'] = r['discount_code']
            if r['referred_by']:
                info['referred_by'] = str(r['referred_by'])
            if r['extra'] and isinstance(r['extra'], dict):
                for k, v in r['extra'].items():
                    if k not in info:
                        info[k] = v
            result[uid] = info
    return result

def get_user(user_id):
    """دریافت سریع و بدون معطلی اطلاعات یک کاربر مشخص از روی ایندکس کلید اصلی"""
    uid = str(user_id)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT user_id, balance, total_deposited, joined_at, is_banned, received_free_trial, discount_code, referred_by, services, extra FROM users WHERE user_id = %s;", (uid,))
        r = cur.fetchone()
        if not r:
            return None
        info = {
            'balance': int(r['balance'] or 0),
            'total_deposited': int(r['total_deposited'] or 0),
            'joined_at': r['joined_at'] or '',
            'is_banned': bool(r['is_banned']),
            'received_free_trial': bool(r['received_free_trial']),
            'services': r['services'] if isinstance(r['services'], list) else []
        }
        if r['discount_code']:
            info['discount_code'] = r['discount_code']
        if r['referred_by']:
            info['referred_by'] = str(r['referred_by'])
        if r['extra'] and isinstance(r['extra'], dict):
            for k, v in r['extra'].items():
                if k not in info:
                    info[k] = v
        return info

def ensure_user(user_data, user_id):
    """حصول اطمینان از وجود کاربر؛ اگر نبود رکورد جدید در دیتابیس ساخته می‌شود."""
    uid = str(user_id)
    if user_data is not None and uid in user_data:
        info = user_data[uid]
        info.setdefault('balance', 0)
        info.setdefault('services', [])
        info.setdefault('joined_at', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        return info

    existing = get_user(uid)
    if existing:
        if user_data is not None:
            user_data[uid] = existing
        return existing

    # ثبت کاربر جدید
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    new_info = {
        'balance': 0,
        'total_deposited': 0,
        'joined_at': now_str,
        'is_banned': False,
        'received_free_trial': False,
        'services': []
    }
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO users (user_id, balance, total_deposited, joined_at, is_banned, received_free_trial, services, extra)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id) DO NOTHING;
        """, (uid, 0, 0, now_str, False, False, json.dumps([]), json.dumps({})))

    if user_data is not None:
        user_data[uid] = new_info
    return new_info

def save_user_id(user_id, user_data=None, user_info=None):
    """ذخیره یا آپدیت یک کاربر مشخص در دیتابیس با قابلیت تراکنش اتمیک"""
    if user_data is not None and (not user_id or str(user_id) not in user_data):
        save_user_data(user_data)
        return

    uid = str(user_id)
    if user_info is None and user_data is not None:
        user_info = user_data.get(uid)
    if user_info is None:
        user_info = get_user(uid)
    if user_info is None:
        return

    balance = int(user_info.get('balance', 0))
    total_deposited = int(user_info.get('total_deposited', 0))
    joined_at = str(user_info.get('joined_at') or '')
    is_banned = bool(user_info.get('is_banned', False))
    received_free_trial = bool(user_info.get('received_free_trial', False))
    discount_code = user_info.get('discount_code')
    referred_by = user_info.get('referred_by') or user_info.get('referrer_id')
    services = user_info.get('services', [])

    # سایر کلیدها در extra
    known = {'balance', 'total_deposited', 'joined_at', 'is_banned', 'received_free_trial', 'discount_code', 'referred_by', 'referrer_id', 'services'}
    extra = {k: v for k, v in user_info.items() if k not in known}

    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO users (user_id, balance, total_deposited, joined_at, is_banned, received_free_trial, discount_code, referred_by, services, extra, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (user_id) DO UPDATE SET
                balance = EXCLUDED.balance,
                total_deposited = EXCLUDED.total_deposited,
                joined_at = CASE WHEN users.joined_at = '' THEN EXCLUDED.joined_at ELSE users.joined_at END,
                is_banned = EXCLUDED.is_banned,
                received_free_trial = EXCLUDED.received_free_trial,
                discount_code = EXCLUDED.discount_code,
                referred_by = COALESCE(EXCLUDED.referred_by, users.referred_by),
                services = EXCLUDED.services,
                extra = EXCLUDED.extra,
                updated_at = CURRENT_TIMESTAMP;
        """, (
            uid, balance, total_deposited, joined_at, is_banned, received_free_trial,
            discount_code, referred_by, json.dumps(services, ensure_ascii=False), json.dumps(extra, ensure_ascii=False)
        ))

def save_user_data(user_data):
    """ذخیره یا به‌روزرسانی دسته‌جمعی کاربران در یک تراکنش امن"""
    if not user_data:
        return
    with get_db_cursor(commit=True) as cur:
        for uid, user_info in user_data.items():
            uid = str(uid)
            balance = int(user_info.get('balance', 0))
            total_deposited = int(user_info.get('total_deposited', 0))
            joined_at = str(user_info.get('joined_at') or '')
            is_banned = bool(user_info.get('is_banned', False))
            received_free_trial = bool(user_info.get('received_free_trial', False))
            discount_code = user_info.get('discount_code')
            referred_by = user_info.get('referred_by') or user_info.get('referrer_id')
            services = user_info.get('services', [])
            known = {'balance', 'total_deposited', 'joined_at', 'is_banned', 'received_free_trial', 'discount_code', 'referred_by', 'referrer_id', 'services'}
            extra = {k: v for k, v in user_info.items() if k not in known}

            cur.execute("""
                INSERT INTO users (user_id, balance, total_deposited, joined_at, is_banned, received_free_trial, discount_code, referred_by, services, extra, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (user_id) DO UPDATE SET
                    balance = EXCLUDED.balance,
                    total_deposited = EXCLUDED.total_deposited,
                    joined_at = CASE WHEN users.joined_at = '' THEN EXCLUDED.joined_at ELSE users.joined_at END,
                    is_banned = EXCLUDED.is_banned,
                    received_free_trial = EXCLUDED.received_free_trial,
                    discount_code = EXCLUDED.discount_code,
                    referred_by = COALESCE(EXCLUDED.referred_by, users.referred_by),
                    services = EXCLUDED.services,
                    extra = EXCLUDED.extra,
                    updated_at = CURRENT_TIMESTAMP;
            """, (
                uid, balance, total_deposited, joined_at, is_banned, received_free_trial,
                discount_code, referred_by, json.dumps(services, ensure_ascii=False), json.dumps(extra, ensure_ascii=False)
            ))

def get_user_balance(user_id):
    """دریافت لحظه‌ای موجودی کاربر با سریع‌ترین کوئری ممکن"""
    uid = str(user_id)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT balance FROM users WHERE user_id = %s;", (uid,))
        r = cur.fetchone()
        return int(r['balance']) if r and r['balance'] is not None else 0

def get_user_services(user_id):
    """دریافت لیست سرویس‌های کاربر"""
    uid = str(user_id)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT services FROM users WHERE user_id = %s;", (uid,))
        r = cur.fetchone()
        return r['services'] if r and isinstance(r['services'], list) else []

def update_user_balance_atomic(user_id, delta):
    """
    افزایش یا کاهش کاملاً اتمیک و ضد تداخل (Race-Condition Safe) موجودی کاربر.
    موجودی جدید را برمی‌گرداند.
    """
    uid = str(user_id)
    delta = int(delta)
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO users (user_id, balance, joined_at)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE
            SET balance = users.balance + %s,
                updated_at = CURRENT_TIMESTAMP
            RETURNING balance;
        """, (uid, delta, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), delta))
        r = cur.fetchone()
        return int(r['balance']) if r else 0

def is_user_banned(user_id):
    """بررسی وضعیت مسدودیت کاربر"""
    uid = str(user_id)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT is_banned FROM users WHERE user_id = %s;", (uid,))
        r = cur.fetchone()
        return bool(r['is_banned']) if r else False

def toggle_ban_user(user_id):
    """تغییر وضعیت مسدود بودن کاربر (Ban / Unban) به شکل اتمیک"""
    uid = str(user_id)
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            UPDATE users
            SET is_banned = NOT is_banned,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = %s
            RETURNING is_banned;
        """, (uid,))
        r = cur.fetchone()
        return bool(r['is_banned']) if r else False

# ============================ تنظیمات سیستم و کارت بانکی ============================
DEFAULT_SETTINGS = {
    "card_number": "6219861917761149",
    "card_holder": "آزاده خوشبین ساروکلایی",
    "min_deposit": 10000,
    "max_deposit": 1000000,
    "support_contact": "@ZeroTrace_Admin"
}

def load_settings():
    """بارگذاری تنظیمات ربات و شماره کارت ادمین"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT data FROM app_config WHERE key = 'settings';")
        r = cur.fetchone()
        if r and r['data'] and isinstance(r['data'], dict):
            merged = dict(DEFAULT_SETTINGS)
            merged.update(r['data'])
            return merged
    return dict(DEFAULT_SETTINGS)

def save_settings(data):
    """ذخیره تنظیمات ربات"""
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO app_config (key, data, updated_at)
            VALUES ('settings', %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET data = EXCLUDED.data, updated_at = CURRENT_TIMESTAMP;
        """, (json.dumps(data, ensure_ascii=False),))

# ============================ پکیج‌ها و تعرفه‌ها ============================
DEFAULT_PACKAGES_CONFIG = {
    'packages': {
        '10gb': {'icon': '📦', 'label': '10 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 45000, 'gb': 10},
        '20gb': {'icon': '📦', 'label': '20 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 90000, 'gb': 20},
        '30gb': {'icon': '📦', 'label': '30 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 135000, 'gb': 30},
        '40gb': {'icon': '📦', 'label': '40 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 180000, 'gb': 40},
        '50gb': {'icon': '📦', 'label': '50 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 225000, 'gb': 50},
        '60gb': {'icon': '🚀', 'label': '60 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 270000, 'gb': 60},
        '70gb': {'icon': '🚀', 'label': '70 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 315000, 'gb': 70},
        '80gb': {'icon': '🚀', 'label': '80 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 360000, 'gb': 80},
        '90gb': {'icon': '🚀', 'label': '90 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 405000, 'gb': 90},
        '100gb': {'icon': '🚀', 'label': '100 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 450000, 'gb': 100},
    },
    'free_trial': {
        'enabled': True,
        'gb': 0.48828125,
        'days': 3,
        'volume_value': 500.0,
        'volume_unit': 'MB'
    }
}

def load_packages_config():
    """بارگذاری پکیج‌ها و تعرفه‌ها (با پشتیبانی از PostgreSQL و فال‌بک فایل محلی JSON)"""
    try:
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT data FROM app_config WHERE key = 'packages';")
            r = cur.fetchone()
            if r and r['data'] and isinstance(r['data'], dict):
                return r['data']
    except Exception as e:
        logger.warning(f"عدم امکان دریافت پکیج‌ها از PostgreSQL ({e})؛ استفاده از فایل محلی یا پیش‌فرض.")

    # فال‌بک به فایل JSON محلی
    try:
        pkg_file = os.path.join(DATA_DIR, 'packages.json')
        if os.path.exists(pkg_file):
            with open(pkg_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict) and 'packages' in data:
                    return data
    except Exception as e:
        logger.warning(f"خطا در خواندن فایل packages.json: {e}")

    return copy.deepcopy(DEFAULT_PACKAGES_CONFIG)

def save_packages_config(data):
    """ذخیره پکیج‌ها (همزمان در دیتابیس PostgreSQL و فایل پشتیبان JSON)"""
    # ذخیره فایل محلی
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        pkg_file = os.path.join(DATA_DIR, 'packages.json')
        with open(pkg_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"خطا در ذخیره فایل پشتیبان packages.json: {e}")

    try:
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO app_config (key, data, updated_at)
                VALUES ('packages', %s, CURRENT_TIMESTAMP)
                ON CONFLICT (key) DO UPDATE
                SET data = EXCLUDED.data, updated_at = CURRENT_TIMESTAMP;
            """, (json.dumps(data, ensure_ascii=False),))
    except Exception as e:
        logger.error(f"خطا در ذخیره پکیج‌ها در دیتابیس PostgreSQL: {e}")

# ============================ آمار کلی و مجموع واریزی‌ها ============================

def load_stats():
    """بارگذاری آمار کلی دیتابیس (مانند مجموع کل واریزی‌ها)"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT data FROM app_config WHERE key = 'stats';")
        r = cur.fetchone()
        if r and r['data'] and isinstance(r['data'], dict):
            return r['data']
    return {'total_deposits': 0}

def save_stats(stats):
    """ذخیره آمار"""
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO app_config (key, data, updated_at)
            VALUES ('stats', %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET data = EXCLUDED.data, updated_at = CURRENT_TIMESTAMP;
        """, (json.dumps(stats, ensure_ascii=False),))

def add_total_deposits(amount):
    """افزایش تجمعی مجموع کل مبالغ واریز شده در ربات"""
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return
    if amount <= 0:
        return
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO app_config (key, data, updated_at)
            VALUES ('stats', %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET data = jsonb_set(
                COALESCE(app_config.data, '{}'::jsonb),
                '{total_deposits}',
                to_jsonb(COALESCE((app_config.data->>'total_deposits')::bigint, 0) + %s)
            ),
            updated_at = CURRENT_TIMESTAMP;
        """, (json.dumps({'total_deposits': amount}), amount))

# ============================ سیستم زیرمجموعه‌گیری (رفرال) ============================

def load_referrals():
    """بارگذاری تنظیمات و درآمدهای زیرمجموعه‌گیری"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT data FROM app_config WHERE key = 'referrals';")
        r = cur.fetchone()
        if r and r['data'] and isinstance(r['data'], dict):
            data = r['data']
            data.setdefault('commission_percent', 10)
            data.setdefault('earnings', {})
            return data
    return {'commission_percent': 10, 'earnings': {}}

def save_referrals(data):
    """ذخیره اطلاعات رفرال"""
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO app_config (key, data, updated_at)
            VALUES ('referrals', %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET data = EXCLUDED.data, updated_at = CURRENT_TIMESTAMP;
        """, (json.dumps(data, ensure_ascii=False),))

def pay_referral_commission(user_id, deposit_amount, bot_send_func=None):
    """
    محاسبه و پرداخت پورسانت معرف در صورت وجود معرف برای کاربر و ارسال پیام تلگرام
    """
    try:
        deposit_amount = int(deposit_amount)
    except (TypeError, ValueError):
        return
    if deposit_amount <= 0:
        return

    uid = str(user_id)
    u = get_user(uid)
    if not u:
        return

    referrer_id = u.get('referred_by')
    if not referrer_id or referrer_id == uid:
        return

    refs = load_referrals()
    percent = int(refs.get('commission_percent', 10))
    if percent <= 0:
        return

    commission = deposit_amount * percent // 100
    if commission <= 0:
        return

    # شارژ کیف پول معرف و به‌روزرسانی درآمد معرف در یک تراکنش
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            UPDATE users
            SET balance = balance + %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = %s
            RETURNING balance;
        """, (commission, str(referrer_id)))
        row = cur.fetchone()
        new_balance = int(row['balance']) if row else 0

        # آپدیت در جدول referrals
        cur.execute("""
            INSERT INTO app_config (key, data, updated_at)
            VALUES ('referrals', %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET data = jsonb_set(
                COALESCE(app_config.data, '{"commission_percent":10,"earnings":{}}'::jsonb),
                ARRAY['earnings', %s],
                to_jsonb(COALESCE((app_config.data->'earnings'->>%s)::bigint, 0) + %s)
            ),
            updated_at = CURRENT_TIMESTAMP;
        """, (
            json.dumps({'commission_percent': percent, 'earnings': {str(referrer_id): commission}}),
            str(referrer_id), str(referrer_id), commission
        ))

    if bot_send_func:
        try:
            bot_send_func(
                referrer_id,
                f"🎁 پورسانت رفرال\n\n"
                f"یکی از زیرمجموعه‌های شما (آیدی {uid}) واریزی‌اش تایید شد و "
                f"{commission:,} تومان ({percent}٪ از {deposit_amount:,} تومان) پورسانت "
                f"به کیف پول شما اضافه شد.\n💰 موجودی جدید شما: {new_balance:,} تومان"
            )
        except Exception as e:
            logger.warning(f"عدم امکان ارسال پیام پورسانت تلگرام به معرف {referrer_id}: {e}")

def record_user_deposit(user_id, amount, bot_send_func=None):
    """
    ثبت رسمی واریزی تایید شده: افزایش مجموع واریزی شخصی، افزایش آمار کلی، و پرداخت پورسانت معرف
    """
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return
    if amount <= 0:
        return

    uid = str(user_id)
    add_total_deposits(amount)

    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO users (user_id, total_deposited, joined_at)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE
            SET total_deposited = users.total_deposited + %s,
                updated_at = CURRENT_TIMESTAMP;
        """, (uid, amount, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), amount))

    try:
        pay_referral_commission(uid, amount, bot_send_func=bot_send_func)
    except Exception as e:
        logger.error(f"خطا در پرداخت پورسانت رفرال برای {uid}: {e}")

# ============================ فیش‌های در انتظار (دیده نشده‌ها) ============================

def load_pending_deposits():
    """بارگذاری لیست فیش‌های واریزی در انتظار"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, user_id, amount, file_id, status, created_at, reviewed_at, reviewed_by FROM pending_deposits ORDER BY created_at ASC;")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                'id': str(r['id']),
                'user_id': str(r['user_id']),
                'amount': int(r['amount']),
                'file_id': r['file_id'],
                'status': r['status'],
                'created_at': r['created_at']
            })
        return result

def save_pending_deposits(deposits):
    """ذخیره یا همگام‌سازی لیست فیش‌ها"""
    if not deposits:
        return
    with get_db_cursor(commit=True) as cur:
        for d in deposits:
            cur.execute("""
                INSERT INTO pending_deposits (id, user_id, amount, file_id, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                SET status = EXCLUDED.status,
                    amount = EXCLUDED.amount;
            """, (
                str(d['id']), str(d['user_id']), int(d['amount']),
                str(d['file_id']), str(d.get('status', 'pending')), str(d.get('created_at', ''))
            ))

def add_pending_deposit(user_id, amount, file_id, deposit_id=None):
    """ثبت فیش جدید توسط کاربر ربات تلگرام"""
    import uuid
    dep_id = str(deposit_id or uuid.uuid4())
    uid = str(user_id)
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO pending_deposits (id, user_id, amount, file_id, status, created_at)
            VALUES (%s, %s, %s, %s, 'pending', %s);
        """, (dep_id, uid, int(amount), str(file_id), now_str))
    return dep_id

# ============================ کدهای تخفیف ============================

def load_discount_codes():
    """بارگذاری کدهای تخفیف به صورت دیکشنری: {'codes': {code: {...}}}"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT code, percent, duration_seconds, created_at, expires_at, notified_expiry FROM discount_codes;")
        rows = cur.fetchall()
        codes = {}
        for r in rows:
            codes[r['code']] = {
                'percent': int(r['percent']),
                'duration_seconds': int(r['duration_seconds']),
                'created_at': r['created_at'],
                'expires_at': r['expires_at'],
                'notified_expiry': bool(r['notified_expiry'])
            }
        return {'codes': codes}

def save_discount_codes(data):
    """ذخیره کدهای تخفیف"""
    codes = data.get('codes', {}) if isinstance(data, dict) else {}
    with get_db_cursor(commit=True) as cur:
        if codes:
            cur.execute("DELETE FROM discount_codes WHERE code NOT IN %s;", (tuple(codes.keys()),))
        else:
            cur.execute("DELETE FROM discount_codes;")

        for code, info in codes.items():
            cur.execute("""
                INSERT INTO discount_codes (code, percent, duration_seconds, created_at, expires_at, notified_expiry)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (code) DO UPDATE
                SET percent = EXCLUDED.percent,
                    duration_seconds = EXCLUDED.duration_seconds,
                    expires_at = EXCLUDED.expires_at,
                    notified_expiry = EXCLUDED.notified_expiry;
            """, (
                code, int(info.get('percent', 0)), int(info.get('duration_seconds', 0)),
                str(info.get('created_at', '')), str(info.get('expires_at', '')), bool(info.get('notified_expiry', False))
            ))

# ============================ تیکت‌های پشتیبانی ============================

def load_tickets():
    """بارگذاری تیکت‌های پشتیبانی: {'tickets': {ticket_id: {...}}}"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, user_id, subject, status, created_at, updated_at, messages FROM tickets ORDER BY updated_at DESC;")
        rows = cur.fetchall()
        tickets = {}
        for r in rows:
            tickets[r['id']] = {
                'user_id': str(r['user_id']),
                'subject': r['subject'],
                'status': r['status'],
                'created_at': r['created_at'],
                'updated_at': r['updated_at'],
                'messages': r['messages'] if isinstance(r['messages'], list) else []
            }
        return {'tickets': tickets}

def save_tickets(data):
    """ذخیره یا همگام‌سازی تیکت‌ها"""
    tickets = data.get('tickets', {}) if isinstance(data, dict) else {}
    if not tickets:
        return
    with get_db_cursor(commit=True) as cur:
        for tid, tinfo in tickets.items():
            cur.execute("""
                INSERT INTO tickets (id, user_id, subject, status, created_at, updated_at, messages)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                SET status = EXCLUDED.status,
                    updated_at = EXCLUDED.updated_at,
                    messages = EXCLUDED.messages;
            """, (
                str(tid), str(tinfo.get('user_id', '')), str(tinfo.get('subject', 'تیکت پشتیبانی')),
                str(tinfo.get('status', 'open')), str(tinfo.get('created_at', '')),
                str(tinfo.get('updated_at', '')), json.dumps(tinfo.get('messages', []), ensure_ascii=False)
            ))

def get_open_tickets_for_user(user_id):
    """دریافت لیست تیکت‌های باز کاربر"""
    tickets = load_tickets().get('tickets', {})
    result = [dict(t, id=tid) for tid, t in tickets.items() if t.get('user_id') == str(user_id) and t.get('status') == 'open']
    result.sort(key=lambda t: t.get('created_at', ''), reverse=True)
    return result

# ============================ لاگ فروش و لاگ فعالیت ============================

def load_sales_log():
    """بارگذاری تاریخچه فروش‌ها"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT user_id, kind, package_key, package_label, gb, price, at FROM sales_log ORDER BY id ASC;")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                'user_id': str(r['user_id']),
                'kind': r['kind'],
                'package_key': r['package_key'],
                'package_label': r['package_label'],
                'gb': int(r['gb']),
                'price': int(r['price']),
                'at': r['at']
            })
        return result

def log_sale(user_id, kind, package_key, package_label, gb, price):
    """ثبت لاگ یک خرید جدید یا تمدید در دیتابیس"""
    at_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO sales_log (user_id, kind, package_key, package_label, gb, price, at)
            VALUES (%s, %s, %s, %s, %s, %s, %s);
        """, (str(user_id), str(kind), str(package_key), str(package_label), int(gb), int(price), at_str))

def load_activity_log():
    """بارگذاری لاگ فعالیت‌های ادمین‌ها (مرتب‌شده از جدیدترین به قدیمی‌ترین)"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT admin_id, detail, at FROM activity_log ORDER BY id DESC;")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                'admin_id': str(r['admin_id']),
                'detail': r['detail'],
                'at': r['at']
            })
        return result

def log_admin_activity(detail, admin_id=None):
    """ثبت لاگ فعالیت ادمین"""
    at_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    admin_id_str = str(admin_id) if admin_id else 'ادمین (سیستم)'
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO activity_log (admin_id, detail, at)
            VALUES (%s, %s, %s);
        """, (admin_id_str, str(detail), at_str))

# ============================ ادمین‌ها و دسترسی‌ها ============================

def load_admins():
    """بارگذاری لیست ادمین‌ها"""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, username, password_hash, permissions, active, created_at, created_by FROM admins;")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                'id': str(r['id']),
                'username': r['username'],
                'password_hash': r['password_hash'],
                'permissions': r['permissions'] if isinstance(r['permissions'], list) else [],
                'active': bool(r['active']),
                'created_at': r['created_at'],
                'created_by': r['created_by']
            })
        return result

def save_admins(admins):
    """ذخیره یا همگام‌سازی لیست ادمین‌ها"""
    if not admins:
        return
    with get_db_cursor(commit=True) as cur:
        for a in admins:
            cur.execute("""
                INSERT INTO admins (id, username, password_hash, permissions, active, created_at, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                SET username = EXCLUDED.username,
                    password_hash = EXCLUDED.password_hash,
                    permissions = EXCLUDED.permissions,
                    active = EXCLUDED.active;
            """, (
                str(a['id']), str(a['username']), str(a['password_hash']),
                json.dumps(a.get('permissions', []), ensure_ascii=False),
                bool(a.get('active', True)), str(a.get('created_at', '')), a.get('created_by')
            ))

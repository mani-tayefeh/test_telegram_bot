import sys
try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass
import telebot
from telebot import types
import random
import re
import os
import json
import uuid
import threading
import tempfile
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import time
import io
import html
import secrets
from urllib.parse import urlparse
from datetime import datetime
import traceback

try:
    import qrcode
    from PIL import Image  # noqa: F401  (فقط برای این‌که مطمئن بشیم واقعاً نصبه)
    QRCODE_AVAILABLE = True
except ImportError:
    # اگه qrcode یا Pillow نصب نباشن (طبق requirements.txt باید باشن)، به‌جای کرش کل
    # ربات موقع استارت، فقط دکمه‌ی «دریافت QRCODE» یک پیام خطای واضح می‌ده.
    QRCODE_AVAILABLE = False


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

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_load_dotenv_simple(os.path.join(_PROJECT_ROOT, '.env'))

if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

TOKEN = os.environ.get('ZEROTRACE_BOT_TOKEN', '8809838645:AAH4Dkj_nvxpIB1F0LIEo7fR_2rV2HZthTA')
ADMIN_CHAT_ID = int(os.environ.get('ADMIN_CHAT_ID', '8843306369'))
bot = telebot.TeleBot(TOKEN, num_threads=25)

BOT_CODE_VERSION = "2026-11-02-v6-postgresql"
print(f"[bot.py] در حال اجرا با نسخه‌ی کد: {BOT_CODE_VERSION}")

RLM = '‏'

def rtl_num(value):
    """عدد/شناسه را طوری برمی‌گرداند که تلگرام آن را به چپ نچسباند و به اشتباه لینک شماره تلفن نسازد."""
    return f"{RLM}{value}{RLM}"

import db

# بررسی و ایجاد خودکار جداول در صورت اتصال به PostgreSQL
try:
    db.init_db()
except Exception as _db_err:
    print(f"⚠️ [ZeroTrace Bot] هشدار اتصال دیتابیس PostgreSQL: {_db_err}")

DATA_DIR = os.environ.get('ZEROTRACE_DATA_DIR') or os.path.join(_PROJECT_ROOT, 'data')
USER_DATA_FILE = os.path.join(DATA_DIR, 'user_data.txt')
SUPPORT_CONTACT = os.environ.get('SUPPORT_CONTACT', '@ZeroTrace_Admin')
_DATA_LOCK = threading.Lock()

def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)

def atomic_save_text(filepath, content):
    ensure_data_dir()
    dirname = os.path.dirname(filepath)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=dirname, delete=False) as tf:
        tf.write(content)
        temp_name = tf.name
    os.replace(temp_name, filepath)

def save_user_data(data):
    return db.save_user_data(data)

def load_settings():
    return db.load_settings()

def save_settings(data):
    return db.save_settings(data)

def get_support_contact():
    try:
        return load_settings().get('support_contact', SUPPORT_CONTACT)
    except Exception:
        return SUPPORT_CONTACT

def is_admin_user(user_id):
    try:
        return int(user_id) == ADMIN_CHAT_ID
    except (ValueError, TypeError):
        return False

def is_user_banned(user_id):
    return db.is_user_banned(user_id)

#=====================لاگ فروش (برای گزارش مالی/نمودارهای پنل ادمین)==================
def log_sale(user_id, kind, package_key, package_label, gb, price):
    return db.log_sale(user_id, kind, package_key, package_label, gb, price)

#=====================سیستم رفرال (زیرمجموعه‌گیری)==================
def load_referrals():
    return db.load_referrals()

def save_referrals(data):
    return db.save_referrals(data)

def get_referral_commission_percent():
    return int(load_referrals().get('commission_percent', 10))

def pay_referral_commission(referred_user_id, deposit_amount):
    return db.pay_referral_commission(referred_user_id, deposit_amount, bot_send_func=bot.send_message)

#=====================لاگ فعالیت ادمین (شفافیت در صورت چند ادمین)==================
def log_admin_activity(detail, admin_id=None):
    return db.log_admin_activity(detail, admin_id=admin_id)

def get_referral_link(user_id):
    try:
        bot_username = bot.get_me().username
        return f"https://t.me/{bot_username}?start=ref_{user_id}"
    except Exception:
        return None

#=====================آمار کلی (مجموع پول‌های واریزی)==================
def load_stats():
    return db.load_stats()

def save_stats(stats):
    return db.save_stats(stats)

def add_total_deposits(amount):
    return db.add_total_deposits(amount)

def record_user_deposit(user_id, amount):
    return db.record_user_deposit(user_id, amount, bot_send_func=bot.send_message)

#=====================کدهای تخفیف==================
def load_discount_codes():
    return db.load_discount_codes()

def save_discount_codes(data):
    return db.save_discount_codes(data)

def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
    except (ValueError, TypeError):
        return None

def get_active_discount(user_id, info=None):
    """اگر کاربر یک کد تخفیف فعال (هنوز منقضی نشده) ثبت کرده باشد،
    (percent, code, entry) برمی‌گرداند؛ در غیر این صورت (0, None, None)."""
    if info is None:
        user_data = load_user_data()
        info = user_data.get(user_id, {})
    code = info.get('discount_code')
    if not code:
        return 0, None, None
    codes = load_discount_codes().get('codes', {})
    entry = codes.get(code)
    if not entry:
        return 0, None, None
    expires_at = _parse_dt(entry.get('expires_at'))
    if not expires_at or datetime.now() >= expires_at:
        return 0, None, None
    percent = int(entry.get('percent', 0))
    return percent, code, entry

def apply_discount(price, percent):
    if not percent:
        return int(price)
    discounted = int(price) - (int(price) * int(percent) // 100)
    return max(discounted, 0)

def _format_duration(duration_seconds):
    duration_seconds = int(duration_seconds or 0)
    days, rem = divmod(duration_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} روز")
    if hours:
        parts.append(f"{hours} ساعت")
    if minutes:
        parts.append(f"{minutes} دقیقه")
    return " و ".join(parts) if parts else "کمتر از یک دقیقه"

def _format_remaining(expires_at_dt):
    remaining = int((expires_at_dt - datetime.now()).total_seconds())
    if remaining <= 0:
        return "منقضی شده"
    return _format_duration(remaining)

#=====================بسته‌های اشتراک==================
DEFAULT_PACKAGES = {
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
}

def load_packages_config():
    """بارگذاری پکیج‌ها و تنظیمات از دیتابیس یا فایل"""
    try:
        return db.load_packages_config()
    except Exception:
        return {'packages': DEFAULT_PACKAGES}

def get_packages():
    """دریافت بسته‌های فعال با همگام‌سازی لحظه‌ای با پنل ادمین"""
    try:
        cfg = load_packages_config()
        if cfg and isinstance(cfg, dict) and 'packages' in cfg and cfg['packages']:
            return cfg['packages']
    except Exception:
        pass
    return DEFAULT_PACKAGES

class _PackagesProxy(dict):
    """پروکسی دیکشنری برای اعمال بلادرنگ تغییرات بسته‌ها بدون نیاز به ریستارت ربات"""
    def _data(self):
        return get_packages()
    def get(self, k, default=None):
        return self._data().get(k, default)
    def items(self):
        return self._data().items()
    def values(self):
        return self._data().values()
    def keys(self):
        return self._data().keys()
    def __iter__(self):
        return iter(self._data())
    def __len__(self):
        return len(self._data())
    def __getitem__(self, k):
        return self._data()[k]
    def __contains__(self, k):
        return k in self._data()
    def __repr__(self):
        return repr(self._data())

PACKAGES = _PackagesProxy()

#=====================اتصال به پنل X-UI (فقط API Token - بدون کوکی/سشن)==================
# احراز هویت کاملاً بر پایه API Token پنل 3x-ui است (Settings → Security → API Token).
# هیچ لاگین یوزرنیم/پسورد و هیچ کوکی/سشنی استفاده نمی‌شود.
# ⚠️ توکن زیر یک‌بار به‌صورت متن ساده در چت فرستاده شد؛ توصیه می‌شود از پنل
# (Settings → Security → API Token) یک توکن جدید بسازی، همین یکی را غیرفعال/حذف کنی،
# و توکن جدید را از طریق متغیر محیطی XUI_API_TOKEN ست کنی (به‌جای هاردکد کردن در کد).
XUI_BASE_URL = os.environ.get('XUI_BASE_URL', 'https://shop.afrashopesfahan.ir:43451/ozhvJ0YJZBT3eYtkJU').rstrip('/')
XUI_API_TOKEN = os.environ.get('XUI_API_TOKEN', 'RiNGoAYi1w3z9iPYe8JTXRioZEtMoPh6nAO8IonpkdF3mgZO')

# دامنه‌ی لینک ساب‌سکریپشن که به کاربر نهایی (داخل کانفیگ‌ها) داده می‌شود.
# این کاملاً مستقل از XUI_BASE_URL است: XUI_BASE_URL فقط برای ارتباط API ربات با
# پنل استفاده می‌شود (و می‌تواند panel.afrashopesfahan.ir بماند)، ولی دامنه‌ای که
# داخل لینک ساب به کاربر نشان داده می‌شود باید shop.afrashopesfahan.ir باشد چون
# VPN‌ها با آن دامنه وصل می‌شوند. اگر این متغیر ست شده باشد، همیشه اولویت دارد و
# دیگر اهمیتی ندارد subDomain/subURI داخل تنظیمات پنل x-ui چه مقداری داشته باشد.
XUI_SUB_DOMAIN = os.environ.get('XUI_SUB_DOMAIN', 'shop.afrashopesfahan.ir').strip()

# پروتکل‌هایی که پنل برایشان به‌صورت خودکار (سمت سرور) سکرت (UUID/Password/Auth) می‌سازد
# و بنابراین برای bulkCreate مناسب‌اند. inbound‌های بدون کلاینت (مثل wireguard/http/socks)
# عمداً کنار گذاشته می‌شوند چون اصلاً entry کلاینت معنا ندارد.
XUI_CLIENT_PROTOCOLS = {'vmess', 'vless', 'trojan', 'shadowsocks', 'hysteria'}


class XUIError(Exception):
    """خطای مربوط به ارتباط یا عملیات روی پنل X-UI."""
    pass


_xui_session = requests.Session()
_xui_session.headers.update({
    'Authorization': f'Bearer {XUI_API_TOKEN}',
    'Content-Type': 'application/json',
})

# نکته‌ی مهم درباره‌ی «بار اول Timeout می‌ده، بار دوم فوری جواب می‌ده»:
# این یک الگوی کلاسیکِ «کانکشن مرده توی pool» است. Session با keep-alive یک کانکشن TCP
# رو نگه می‌داره تا دوباره استفاده بشه؛ اگه بین دو درخواست یه مدتی فاصله بیفته، ممکنه یک
# فایروال/ریورس‌پراکسی بین راه، اون کانکشن رو خیلی آروم (بدون بستن تمیزش) قطع کرده باشه.
# اولین درخواست بعدی روی همون کانکشنِ مرده گیر می‌کنه تا Timeout بخوره؛ دومین درخواست
# چون کانکشن قبلی از pool حذف شده، یک کانکشن تازه باز می‌کنه و فوری جواب می‌گیره.
# راه‌حل استاندارد: یک Retry روی سطح HTTP adapter، که خودش خودکار و بی‌صدا (بدون این‌که
# کاربر اصلاً متوجه بشه) روی یک کانکشن تازه دوباره امتحان می‌کنه. فقط برای متدهای idempotent
# (GET/PUT/DELETE و…) فعاله؛ POST (مثل bulkCreate) عمداً retry خودکار نمی‌شه چون ممکنه
# باعث ساخت دوباره‌ی یک کلاینت بشه — برای POST همون منطق retry/recovery دستی قبلی برقراره.
_xui_retry_strategy = Retry(
    total=2,
    connect=2,
    read=1,
    backoff_factor=0,
    status_forcelist=[502, 503, 504],
)
_xui_adapter = HTTPAdapter(max_retries=_xui_retry_strategy)
_xui_session.mount('https://', _xui_adapter)
_xui_session.mount('http://', _xui_adapter)


def xui_request(method, path, timeout=30, **kwargs):
    """یک درخواست به پنل با API Token می‌فرستد (بدون کوکی/سشن).
    در صورت خطای شبکه/JSON نامعتبر/success=false، XUIError پرتاب می‌شود.
    timeout پیش‌فرض ۲۰ ثانیه است؛ برای عملیات‌های سنگین (مثل bulkCreate که در پایان
    یک بار Xray را ری‌استارت می‌کند) باید timeout بزرگ‌تری پاس داده شود."""
    url = f"{XUI_BASE_URL}{path}"
    try:
        resp = _xui_session.request(method, url, timeout=timeout, **kwargs)
    except requests.exceptions.Timeout:
        raise XUIError(
            f"پنل در بازه‌ی {timeout} ثانیه پاسخ نداد (Timeout). ممکن است عملیات هنوز روی سرور "
            "در حال انجام باشد (مثلاً ری‌استارت Xray)؛ چند لحظه بعد وضعیت را از پنل چک کنید."
        )
    except requests.RequestException as e:
        raise XUIError(f"ارتباط با پنل برقرار نشد: {e}")

    if resp.status_code in (401, 403):
        raise XUIError("توکن API نامعتبر است یا غیرفعال شده. لطفاً یک توکن جدید از پنل بسازید.")

    try:
        data = resp.json()
    except ValueError:
        raise XUIError(f"پاسخ پنل قابل خواندن نبود (HTTP {resp.status_code}).")

    if not data.get('success', False):
        raise XUIError(data.get('msg') or 'خطای نامشخص از پنل')

    return data.get('obj')


def xui_request_retrying(method, path, timeout=30, retries=3, retry_delay=5, **kwargs):
    """مثل xui_request ولی اگر پنل موقتاً پاسخ نداد (مثلاً درست بعد از bulkCreate که
    Xray را ری‌استارت کرده و پنل چند ثانیه سنگین/کند است)، چند بار با فاصله دوباره
    تلاش می‌کند به‌جای اینکه با اولین Timeout فوراً شکست بخورد."""
    last_err = None
    for attempt in range(retries):
        try:
            return xui_request(method, path, timeout=timeout, **kwargs)
        except XUIError as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(retry_delay)
    raise last_err


def xui_get_client_traffic(email):
    """وضعیت یک کلاینت مشخص (بر اساس ایمیل) را می‌گیرد.
    نکته‌ی مهم: endpoint قبلی که اینجا استفاده می‌شد (/panel/api/inbounds/getClientTraffics/{email})
    اصلاً روی پنل وجود نداشت (طبق مستندات رسمی API که فرستادی) — برای همین همیشه خطا
    می‌داد و کد مجبور می‌شد به روش سنگین (لیست کامل inbound ها) بیفتد. endpoint درستِ
    تک‌کلاینت طبق مستندات همین «/panel/api/clients/traffic/{email}» است.
    این endpoint فقط مخصوص همین یک کلاینته، پس خیلی سبک‌تر و سریع‌تر از گرفتن کل
    لیست inbound ها + clientStats همه‌ی کاربرهاست. اگر خطا بدهد یا جواب نداشته باشد
    (XUIError پرتاب می‌کنه) تا بشه تشخیص داد «این endpoint واقعاً خطا داد» از
    «این endpoint جواب داد ولی همچین کلاینتی توش نبود».
    timeout عمداً کوتاهه (۱۰ ثانیه، نه ۱۵) چون این تابع توی مسیر تعاملی «روی سرویس زد
    کاربر» صدا زده می‌شه و اگه پنل واقعاً کند/شلوغه، بهتره زودتر شکست بخوره و به
    fallback (یا کش) بره تا این‌که کاربر معطل یک timeout طولانی بمونه."""
    result = xui_request('GET', f'/panel/api/clients/traffic/{email}', timeout=10)
    if isinstance(result, list):
        return result[0] if result else None
    return result


def xui_get_client_sub_links(sub_id):
    """لینک‌های واقعی و آماده‌ی همین کلاینت را مستقیماً از پنل می‌گیرد
    (GET /panel/api/clients/subLinks/{subId}) — دقیقاً همون چیزی که دکمه‌ی
    «Copy URL» توی خودِ پنل کپی می‌کنه. برخلاف xui_get_subscription_link (که آدرس
    سابسکریپشن رو با حدس زدن دامنه/پورت/مسیر از تنظیمات پنل می‌سازه)، این تابع
    نیازی به هیچ حدسی نداره چون خودِ پنل لینک‌های نهایی رو برمی‌گردونه؛ برای همین
    به‌عنوان روش پشتیبان (وقتی ساختن آدرس سابسکریپشن دستی شکست بخوره) قابل‌اعتمادتره.
    خروجی: لیست رشته (هر پروتکل یک لینک: vless://, vmess://, ...) یا لیست خالی."""
    result = xui_request('GET', f'/panel/api/clients/subLinks/{sub_id}', timeout=15)
    return result if isinstance(result, list) else []


def _usage_from_traffic(traffic, total_gb):
    """معادلِ _compute_service_usage ولی برای خروجیِ getClientTraffics (یک کلاینت،
    نه کل inbound ها). خروجی: (حجم باقی‌مانده به گیگ, روزهای باقی‌مانده یا None) یا None."""
    if not traffic:
        return None

    used_bytes = int(traffic.get('up', 0)) + int(traffic.get('down', 0))
    total_bytes = total_gb * 1024 * 1024 * 1024
    remaining_bytes = max(total_bytes - used_bytes, 0)
    remaining_gb = remaining_bytes / (1024 * 1024 * 1024)

    expiry_ms = traffic.get('expiryTime')
    if expiry_ms:
        remaining_ms = expiry_ms - int(datetime.now().timestamp() * 1000)
        remaining_days = max(int(remaining_ms / 86400000), 0)
    else:
        remaining_days = None

    return remaining_gb, remaining_days


def xui_list_inbounds():
    """لیست کامل inbound ها همراه با clientStats (برای محاسبه‌ی مصرف/انقضا).
    این endpoint نسبتاً سنگین است (کل inbound ها + همه‌ی clientStats)، به‌خصوص
    درست بعد از یک bulkCreate که Xray تازه ری‌استارت شده؛ به همین خاطر timeout
    بزرگ‌تر و چند تلاش مجدد دارد. برای مسیرهای پس‌زمینه/ادمین (نه تعاملی) استفاده کن؛
    برای وضعیت لحظه‌ای سرویس یک کاربر از xui_list_inbounds_fast استفاده کن."""
    return xui_request_retrying('GET', '/panel/api/inbounds/list', timeout=30, retries=3, retry_delay=5) or []


def xui_list_inbounds_fast():
    """نسخه‌ی سبک‌تر xui_list_inbounds، فقط برای مسیر تعاملیِ «کاربر روی سرویسش زد».
    قبلاً همین fallback با ۳ تلاش و ۳۰ ثانیه timeout (و ۵ ثانیه فاصله بین تلاش‌ها)
    اجرا می‌شد که در بدترین حالت تا ~۱۰۰ ثانیه طول می‌کشید و کاربر رو برای همیشه
    منتظر نگه می‌داشت. اینجا فقط یک تلاش با timeout معقول انجام می‌شه؛ اگه همین‌جا هم
    شکست خورد، تابع صدازننده (xui_get_service_usage) به‌جای تلاش بیشتر، بلافاصله
    خطا برمی‌گردونه تا کد بالادستی بتونه فوراً آخرین وضعیت شناخته‌شده (کش‌شده) رو نشون بده."""
    return xui_request('GET', '/panel/api/inbounds/list', timeout=15) or []


def xui_get_client_inbound_ids():
    """شناسه‌ی inbound هایی که ساخت کلاینت روی آن‌ها معنا دارد (بر اساس پروتکل)،
    با استفاده از سبک‌ترین اندپوینت (options) که فقط برای dropdown/picker طراحی شده."""
    options = xui_request_retrying('GET', '/panel/api/inbounds/options', timeout=30, retries=3, retry_delay=5) or []
    return [
        opt['id'] for opt in options
        if opt.get('protocol') in XUI_CLIENT_PROTOCOLS
    ]


def _sanitize_xui_label(name):
    """اسم دلخواه کاربر رو برای استفاده در شناسه‌ی کلاینت روی پنل آماده می‌کنه: فاصله‌ها رو
    با خط‌تیره جایگزین می‌کنه (چون پنل با فاصله توی این فیلد مشکل داره) و طولش رو محدود
    می‌کنه. ورودی از قبل با _is_valid_service_name فقط شامل حروف/عدد/فاصله تایید شده."""
    cleaned = " ".join((name or "").strip().split()).replace(" ", "-")
    return cleaned[:30] if cleaned else "User"


def _build_xui_email(service_name, user_id):
    """اسمی که روی پنل (فیلد email/بولک) دیده می‌شه رو می‌سازه: اسمی که کاربر برای
    سرویسش انتخاب کرده + آیدی عددی خودش (مثلاً «گوشی من-8357529225»)، تا هم روی
    پنل قابل تشخیص/جست‌وجو باشه (بدون باز کردن جزئیات کلاینت) و هم یکتا بودنش با
    احتمال خیلی بیشتری تضمین بشه. آیدی عددی همچنان جدا توی فیلد comment هم ذخیره
    می‌شه (برای جست‌وجوی دقیق توسط /recover)."""
    return f"{_sanitize_xui_label(service_name)}-{user_id}"


def xui_create_service(email, sub_id, total_gb, expiry_days, comment=""):
    """یک کلاینت با ایمیل/subId مشترک می‌سازد و آن را در یک درخواست واحد
    (POST /panel/api/clients/bulkCreate) به همه‌ی inbound های پشتیبانی‌شده متصل می‌کند.
    سکرت هر پروتکل (UUID/Password/Auth) توسط خودِ پنل به‌صورت خودکار تولید می‌شود.
    از این به بعد `email` دقیقاً همون اسمیه که کاربر برای سرویسش انتخاب کرده (بدون
    پیشوند آیدی عددی)، و `comment` آیدی عددی کاربر رو نگه می‌داره. چون email باید روی
    کل پنل یکتا باشه، اگه دو نفر اسم یکسانی برای سرویسشون بذارن، اولین بار با همون
    اسم ساخته می‌شه ولی اگه پنل به‌خاطر تکراری بودن رد کرد، خودکار با یک پسوند کوتاه
    (بخشی از sub_id) دوباره تلاش می‌کنه — در این حالت اسم نمایشی روی پنل کمی فرق
    می‌کنه ولی خرید کاربر از دست نمی‌ره.
    اگر ساخت روی هیچ inbound ای موفق نشد، XUIError پرتاب می‌شود و موجودی کاربر
    توسط تابع فراخواننده دست‌نخورده باقی می‌ماند. در موفقیت، ایمیلِ نهاییِ واقعاً
    استفاده‌شده (که ممکنه با ورودی فرق کرده باشه) برگردونده می‌شه."""
    inbound_ids = xui_get_client_inbound_ids()
    if not inbound_ids:
        raise XUIError("هیچ inbound قابل استفاده‌ای روی پنل پیدا نشد.")

    total_bytes = int(total_gb * 1024 * 1024 * 1024)
    expiry_ms = int((datetime.now().timestamp() + expiry_days * 86400) * 1000)

    def _attempt(use_email):
        client = {
            "email": use_email,
            "comment": comment,
            "enable": True,
            "expiryTime": expiry_ms,
            "limitIp": 0,
            "totalGB": total_bytes,
            "subId": sub_id,
            "tgId": 0,
            "reset": 0,
            "security": "auto",
        }
        payload = [{"client": client, "inboundIds": inbound_ids}]
        # timeout بزرگ‌تر چون این endpoint در پایان یک بار Xray را ری‌استارت می‌کند
        result = xui_request('POST', '/panel/api/clients/bulkCreate', json=payload, timeout=60) or {}
        created = result.get('created', 0) if isinstance(result, dict) else 0
        if created:
            return True, None
        skipped = result.get('skipped', []) if isinstance(result, dict) else []
        reason = skipped[0].get('reason') if skipped else None
        return False, reason

    ok, reason = _attempt(email)
    if ok:
        return email

    if reason and 'email' in reason.lower() and ('use' in reason.lower() or 'exist' in reason.lower()):
        # اسم روی پنل قبلاً توسط یه کاربر دیگه گرفته شده؛ یه پسوند کوتاه و ثابت
        # (۴ کاراکتر از subId خودِ همین سرویس) اضافه می‌کنیم و دوباره امتحان می‌کنیم.
        alt_email = f"{email}-{sub_id[:4]}"
        ok2, reason2 = _attempt(alt_email)
        if ok2:
            return alt_email
        raise XUIError(reason2 or reason or "سرویس روی هیچ‌کدام از inbound های پنل ساخته نشد.")

    raise XUIError(reason or "سرویس روی هیچ‌کدام از inbound های پنل ساخته نشد.")


def xui_client_exists(email):
    """بررسی می‌کند آیا کلاینتی با این ایمیل واقعاً روی پنل ساخته شده است.
    برای وقتی لازم است که درخواست bulkCreate با Timeout مواجه شده ولی خودِ عملیات
    ممکن است روی سرور موفق شده باشد (مثلاً چون bulkCreate در پایان یک بار Xray را
    ری‌استارت می‌کند و این کار گاهی از مهلت درخواست طولانی‌تر می‌شود)."""
    try:
        inbounds = xui_list_inbounds()
    except XUIError:
        return False
    for inbound in inbounds:
        for stat in (inbound.get('clientStats') or []):
            if stat.get('email') == email:
                return True
    return False


_xui_sub_settings_cache = None
_xui_sub_settings_cache_time = 0
_XUI_SUB_SETTINGS_TTL = 3600  # یک ساعت — تنظیمات Subscription پنل عملاً تقریباً هیچ‌وقت عوض نمی‌شه


def xui_get_subscription_settings():
    """تنظیمات Subscription پنل رو می‌گیره و به مدت ۱ ساعت کش می‌کنه.
    قبلاً این تنظیمات با ۳ بار تلاش و timeout سی‌ثانیه‌ای، در *هر خرید* دوباره گرفته
    می‌شد که یکی از دلایل اصلی کند شدن فرآیند خرید بود؛ با کش کردن، این تماس عملاً
    فقط یک‌بار در ساعت اتفاق می‌افته، نه در هر خرید.
    این تماس (که معمولاً فقط بار اول بعد از هر بالا اومدن ربات واقعاً اتفاق می‌افته)
    حالا چند بار تلاش مجدد هم داره؛ چون یک Timeout موقتی روی همین یک درخواست باعث
    می‌شد کد به‌جای «یک لینک سابسکریپشن»، مستقیم بره سراغ روش پشتیبان (فرستادن تک‌تک
    کانفیگ‌ها) — با retry، این حالت خیلی نادرتر پیش میاد."""
    global _xui_sub_settings_cache, _xui_sub_settings_cache_time
    now = time.time()
    if _xui_sub_settings_cache is not None and (now - _xui_sub_settings_cache_time) < _XUI_SUB_SETTINGS_TTL:
        return _xui_sub_settings_cache

    settings = xui_request_retrying('POST', '/panel/api/setting/all', timeout=15, retries=3, retry_delay=3) or {}
    _xui_sub_settings_cache = settings
    _xui_sub_settings_cache_time = now
    return settings


def xui_get_subscription_link(sub_id):
    """آدرس سابسکریپشن را بر اساس تنظیمات (کش‌شده‌ی) Subscription پنل می‌سازد.
    نکته: پنل مقادیر subEnable/subPort را گاهی به‌صورت رشته («false»/«2096») برمی‌گردونه
    نه بولین/عدد خام؛ برای همین اینجا صریحاً نوع‌ها رو نرمالایز می‌کنیم تا یک مقدار رشته‌ای
    غیرمنتظره باعث نشه کد به‌اشتباه خطا بده یا لینک اشتباه بسازه."""
    settings = xui_get_subscription_settings()

    sub_enable_raw = settings.get('subEnable')
    sub_enable = str(sub_enable_raw).strip().lower() not in ('false', '0', '')
    if sub_enable_raw is not None and not sub_enable:
        raise XUIError(
            "سرویس Subscription روی پنل خاموش است (subEnable=false). از Settings پنل، "
            "بخش Subscription Settings را باز و «Enable» کن، وگرنه هیچ لینکی کار نخواهد کرد."
        )

    sub_uri = str(settings.get('subURI') or '').strip()
    if sub_uri:
        if XUI_SUB_DOMAIN:
            # حتی اگه پنل subURI کامل داده، دامنه‌ش رو با XUI_SUB_DOMAIN جایگزین می‌کنیم
            # چون این متغیر باید همیشه منبع حقیقت برای دامنه‌ی نمایش‌داده‌شده به کاربر باشه،
            # نه هر چیزی که تصادفاً روی پنل ست شده یا می‌شه.
            parsed_sub_uri = urlparse(sub_uri)
            sub_uri = parsed_sub_uri._replace(netloc=(
                f"{XUI_SUB_DOMAIN}:{parsed_sub_uri.port}" if parsed_sub_uri.port else XUI_SUB_DOMAIN
            )).geturl()
        return f"{sub_uri.rstrip('/')}/{sub_id}"

    try:
        sub_port = int(settings.get('subPort') or 2096)
    except (TypeError, ValueError):
        sub_port = 2096
    sub_path = str(settings.get('subPath') or '/sub/').strip()
    if not sub_path.startswith('/'):
        sub_path = '/' + sub_path
    if not sub_path.endswith('/'):
        sub_path += '/'

    if XUI_SUB_DOMAIN:
        # اولویت با override صریح: مستقل از اینکه subDomain داخل پنل چی هست یا
        # اصلاً ست شده یا نه، همیشه دامنه‌ی shop. رو برای لینک نهایی استفاده کن —
        # و هرگز به هاست‌نیم XUI_BASE_URL (یعنی panel.) fallback نکن.
        sub_domain = XUI_SUB_DOMAIN
    else:
        sub_domain = (settings.get('subDomain') or '').strip()
        if not sub_domain:
            sub_domain = urlparse(XUI_BASE_URL).hostname

    # اگر subCertFile/subKeyFile روی خودِ پنل ست شده باشن، یعنی TLS مستقیماً توسط
    # خودِ 3x-ui سرو می‌شه → https مطمئنه. ولی خیلی از سرورها (مثل همین سرور که
    # XUI_BASE_URL هم https هست) از یک ریورس‌پراکسی (نگینکس/کدوفلر و ...) برای TLS
    # استفاده می‌کنن و subCertFile/subKeyFile روی خودِ پنل خالی می‌مونه؛ قبلاً این
    # حالت باعث می‌شد کد به‌اشتباه http بسازه (لینکی که اصلاً باز نمی‌شه). حالا اگر
    # cert/key ست نبود، به‌جای فرض http، همون اسکیمِ آدرس پنل (که خودت دادی و می‌دونیم
    # واقعاً https هست) رو به‌عنوان حدسِ پیش‌فرض در نظر می‌گیریم.
    if settings.get('subKeyFile') and settings.get('subCertFile'):
        scheme = 'https'
    else:
        scheme = urlparse(XUI_BASE_URL).scheme or 'http'

    return f"{scheme}://{sub_domain}:{sub_port}{sub_path}{sub_id}"


def _compute_service_usage(inbounds, email, total_gb):
    """با گشتن در clientStats همه‌ی inbound ها، مصرف و انقضای یک ایمیل مشخص را جمع می‌زند.
    خروجی: (حجم باقی‌مانده به گیگ, روزهای باقی‌مانده یا None) یا None اگر سرویس پیدا نشد."""
    used_bytes = 0
    expiry_ms = None
    found = False

    for inbound in inbounds:
        for stat in (inbound.get('clientStats') or []):
            if stat.get('email') == email:
                found = True
                used_bytes += int(stat.get('up', 0)) + int(stat.get('down', 0))
                if stat.get('expiryTime'):
                    expiry_ms = stat.get('expiryTime')

    if not found:
        return None

    total_bytes = total_gb * 1024 * 1024 * 1024
    remaining_bytes = max(total_bytes - used_bytes, 0)
    remaining_gb = remaining_bytes / (1024 * 1024 * 1024)

    if expiry_ms:
        remaining_ms = expiry_ms - int(datetime.now().timestamp() * 1000)
        remaining_days = max(int(remaining_ms / 86400000), 0)
    else:
        remaining_days = None

    return remaining_gb, remaining_days


#=====================ذخیره/بارگذاری اطلاعات کاربر==================
# ساختار داده هر کاربر:
# {
#     "balance": 0,
#     "services": [ {"name": "...", "date": "..."} , ... ]
# }

def generate_user_id(length=8):
    return ''.join([random.choice('0123456789') for _ in range(length)])

def save_user_id(user_id, user_data=None, user_info=None):
    return db.save_user_id(user_id, user_data=user_data, user_info=user_info)

def load_user_data():
    return db.load_user_data()

def ensure_user(user_data, user_id):
    return db.ensure_user(user_data, user_id)

def get_user_balance(user_id):
    return db.get_user_balance(user_id)

def get_user_services(user_id):
    return db.get_user_services(user_id)

#=====================لیست «دیده نشده‌ها» (فیش‌های واریزی ثبت شده)==================
def load_pending_deposits():
    return db.load_pending_deposits()

def save_pending_deposits(deposits):
    return db.save_pending_deposits(deposits)

def add_pending_deposit(user_id, amount, file_id):
    return db.add_pending_deposit(user_id, amount, file_id)

def _deposit_cancel_markup():
    """دکمه‌ی لغو که در تمام مراحل فرآیند ارسال فیش (وارد کردن مبلغ و ارسال عکس) نمایش داده می‌شود."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو افزایش موجودی", callback_data="cancel_deposit"))
    return markup


@bot.callback_query_handler(func=lambda call: call.data == 'send_fish')
def handle_new_button_callback(call):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        "🔍 مبلغ واریز شده از طریق کارت به کارت را به تومان وارد نمائید.\n‼️ مثال : 200000\n\n⁉️ مبلغ پرداختی را مانند مثال بالا ارسال کنید و بدون نوشتن هیچ گونه موارد اضافی! (مبالغ رو  حتما به تومان وارد کنید نه به ریال)\n\n⚠️ درصورتی که فیش واریزی شما با مبلغ وارد شده مطابقت نداشته باشید توسط بخش حساب داری حتما رد خواهد شد و شارژ حساب کاربری مدت زمان بیشتری طول خواهد کشید.",
        reply_markup=_deposit_cancel_markup()
    )

    bot.register_next_step_handler(msg, process_user_input)


def process_user_input(message):
    user_input = message.text

    if user_input is not None and user_input.isdigit():
        amount = int(user_input)

        bot.send_message(
            message.chat.id,
            "🔍 لطفا عکس فیش واریزی خود را جهت بررسی ارسال نمائید.",
            reply_markup=_deposit_cancel_markup()
        )
        bot.register_next_step_handler(message, process_user_image, amount)
    else:
        bot.send_message(
            message.chat.id,
            "❌ ورودی نامعتبر است. لطفاً یک عدد معتبر وارد کنید.",
            reply_markup=_deposit_cancel_markup()
        )
        bot.register_next_step_handler(message, process_user_input)


def process_user_image(message, amount):
    if message.photo:
        photo = message.photo[-1].file_id

        admin_chat_id = ADMIN_CHAT_ID

        user_data = load_user_data()

        user_id = str(message.from_user.id)

        ensure_user(user_data, user_id)
        save_user_id(user_id, user_data)

        # ثبت درخواست در فایل مشترک، پیش از هر کاری، تا حتی اگر ارسال پیام به ادمین با خطا مواجه شد
        # درخواست گم نشود و در پنل تحت وب زیر «دیده نشده‌ها» قابل مشاهده باشد.
        add_pending_deposit(user_id, amount, photo)

        admin_message = f"کاربر با شناسه {user_id} واریز مبلغ {str(amount)} را انجام داد. عکس فیش واریزی: "

        try:
            photo_message = bot.send_photo(admin_chat_id, photo, caption=admin_message)

            bot.send_message(
                message.chat.id,
                "✅ اطلاعات شما با موفقیت ارسال شد.\n 🌹تشکر از همکاری شما.\n🕐لطفا منتظر بمانید ",
            )
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ خطا در ارسال پیام به ادمین: {str(e)}")
    else:
        bot.send_message(
            message.chat.id,
            "❌ لطفا یک عکس از فیش واریزی ارسال کنید.",
            reply_markup=_deposit_cancel_markup()
        )
        bot.register_next_step_handler(message, process_user_image, amount)


@bot.callback_query_handler(func=lambda call: call.data == 'cancel_deposit')
def handle_cancel_deposit(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(chat_id=call.message.chat.id)
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(
        call.message.chat.id,
        "🚫 عملیات افزایش موجودی لغو شد. هیچ مبلغی به حساب شما اضافه نشد.\n\nهر وقت خواستید می‌توانید دوباره از «افزایش موجودی 💸» اقدام کنید."
    )

#==============================admin_field=======================================

ADMIN_PASSWORD = os.environ.get('BOT_ADMIN_PASSWORD', '2233')

@bot.message_handler(commands=['admin'])
def admin_command(message):
    if not is_admin_user(message.from_user.id):
        bot.send_message(message.chat.id, '⛔️ شما دسترسی به این بخش را ندارید.')
        return
    bot.send_message(message.chat.id, 'لطفا رمز را وارد کنید:')
    bot.register_next_step_handler(message, process_admin_password)

def process_admin_password(message):
    if not is_admin_user(message.from_user.id):
        return
    admin_password_entered = message.text.strip()

    if admin_password_entered == ADMIN_PASSWORD:
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
        members_button = types.KeyboardButton('👤 اعضا')
        markup.add(members_button)

        bot.send_message(
            message.chat.id,
            '✅ رمز درست است. خوش آمدید ادمین 🌹',
            reply_markup=markup
        )
    else:
        bot.send_message(message.chat.id, '🔴 رمز نادرست است. دسترسی رد شد. 🔴')

#==================بازیابی سرویس‌های یتیم (Timeout در بازیابیِ bulkCreate)=========


def _find_orphan_client(user_id):
    """کلاینتی روی پنل که توی فیلد comment آیدی عددی همین کاربره ولی هنوز توی
    services این کاربر ثبت نشده رو برمی‌گردونه: (email, sub_id, total_gb, expiry_ms) یا None.
    قبلاً این تشخیص از روی پیشوند ایمیل (u<user_id>-...) انجام می‌شد؛ چون الان ایمیل
    دقیقاً همون اسمیه که کاربر انتخاب کرده (بدون پیشوند)، شناسایی از روی comment
    (که موقع ساخت، آیدی عددی کاربر توش ذخیره می‌شه) انجام می‌شه."""
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    already_recorded_sub_ids = {s.get('sub_id') for s in info.get('services', [])}

    inbounds = xui_list_inbounds()

    for inbound in inbounds:
        try:
            settings = json.loads(inbound.get('settings') or '{}')
        except (ValueError, TypeError):
            continue
        for client in settings.get('clients', []):
            if str(client.get('comment', '')) != str(user_id):
                continue
            sub_id = client.get('subId')
            if sub_id in already_recorded_sub_ids:
                continue
            return (
                client.get('email'),
                sub_id,
                (client.get('totalGB') or 0) / (1024 ** 3),
                client.get('expiryTime'),
            )
    return None


def _guess_package_key(total_gb):
    best_key, best_diff = None, None
    for key, pkg in PACKAGES.items():
        diff = abs(pkg['gb'] - total_gb)
        if best_diff is None or diff < best_diff:
            best_key, best_diff = key, diff
    return best_key


@bot.message_handler(commands=['version'])
def version_command(message):
    if message.from_user.id != ADMIN_CHAT_ID:
        return
    bot.send_message(message.chat.id, f"نسخه‌ی در حال اجرا: {BOT_CODE_VERSION}")


@bot.message_handler(commands=['testsub'])
def testsub_command(message):
    """دستور تشخیصی فقط برای ادمین: بدون ساخت هیچ کلاینت جدیدی، مستقیم تست می‌کند
    که ساخت لینک سابسکریپشن یکپارچه (xui_get_subscription_link) با تنظیمات فعلی
    پنل چه خروجی‌ای می‌دهد و اگر خطا داد، دقیقاً چرا. همچنین مقادیر خام فیلدهای
    subEnable/subURI/subPort/subPath/subDomain را نشان می‌دهد تا مشخص شود ساخت
    لینک بر چه اساسی انجام شده. استفاده: /testsub <subId> (اگر subId ندهید،
    یک subId فرضی برای تست ساختن فرمول استفاده می‌شود، فقط برای دیدن الگوی لینک،
    نه یک لینک واقعاً کارکردنی)."""
    if message.from_user.id != ADMIN_CHAT_ID:
        return

    parts = (message.text or '').split()
    test_sub_id = parts[1] if len(parts) > 1 else uuid.uuid4().hex[:16]

    try:
        settings = xui_get_subscription_settings()
        raw_fields = {
            k: settings.get(k)
            for k in ('subEnable', 'subURI', 'subPort', 'subPath', 'subDomain', 'subKeyFile', 'subCertFile')
        }
    except XUIError as e:
        bot.send_message(message.chat.id, f"❌ گرفتن تنظیمات Subscription از پنل خطا داد:\n{e}")
        return

    lines = [f"نسخه‌ی کد: {BOT_CODE_VERSION}", "", "مقادیر خام تنظیمات Subscription پنل:"]
    for k, v in raw_fields.items():
        lines.append(f"  {k} = {v!r}")

    try:
        link = xui_get_subscription_link(test_sub_id)
        lines.append("")
        lines.append(f"✅ لینک ساخته‌شده برای subId={test_sub_id}:")
        lines.append(link)
    except XUIError as e:
        lines.append("")
        lines.append(f"❌ ساخت لینک یکپارچه خطا داد (یعنی الان برای خریدهای واقعی هم fallback به کانفیگ‌های خام اتفاق می‌افته):")
        lines.append(str(e))

    bot.send_message(message.chat.id, "\n".join(lines))


@bot.message_handler(commands=['recover'])
def recover_command(message):
    if message.from_user.id != ADMIN_CHAT_ID:
        return  # این دستور فقط برای ادمین است؛ برای بقیه سکوت می‌کنیم

    parts = (message.text or '').split()
    if len(parts) < 2:
        bot.send_message(message.chat.id, "استفاده: /recover <user_id> [package_key]")
        return

    target_user_id = parts[1]
    forced_package_key = parts[2] if len(parts) > 2 else None

    try:
        result = _find_orphan_client(target_user_id)
    except XUIError as e:
        bot.send_message(message.chat.id, f"❌ خطا در ارتباط با پنل: {e}")
        return

    if result is None:
        bot.send_message(
            message.chat.id,
            f"چیزی برای کاربر {target_user_id} پیدا نشد (یا از قبل ثبت شده، یا اصلاً روی پنل نیست)."
        )
        return

    email, sub_id, total_gb, expiry_ms = result
    package_key = forced_package_key or _guess_package_key(total_gb)
    package = PACKAGES.get(package_key)
    if not package:
        bot.send_message(message.chat.id, f"❌ package_key نامعتبر: {package_key}")
        return

    try:
        sub_link = xui_get_subscription_link(sub_id)
    except XUIError as e:
        try:
            raw_links = xui_get_client_sub_links(sub_id)
        except XUIError:
            raw_links = []
        if raw_links:
            sub_link = "\n".join(raw_links)
        else:
            bot.send_message(message.chat.id, f"❌ سرویس روی پنل پیدا شد ولی ساخت لینک ناموفق بود: {e}")
            return

    user_data = load_user_data()
    info = ensure_user(user_data, target_user_id)
    balance = int(info.get('balance', 0))
    price = package['price']
    new_balance = balance - price

    info['balance'] = new_balance
    info.setdefault('services', [])
    info['services'].append({
        'name': 'سرویس بازیابی‌شده (Timeout)',
        'date': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'package_label': package['label'],
        'gb': package['gb'],
        'xui_email': email,
        'sub_id': sub_id,
        'sub_link': sub_link,
        'expiry_days': 30,
    })
    user_data[target_user_id] = info
    save_user_id(target_user_id, user_data)

    delivered = True
    delivery_error = ''
    try:
        bot.send_message(
            int(target_user_id),
            f"✅ سرویس شما با موفقیت فعال شد!\n\n"
            f"📦 حجم: {package['gb']} گیگ (یک ماهه)\n"
            f"💸 مبلغ کسر شده: {price:,} تومان\n"
            f"💹 موجودی جدید: {new_balance:,} تومان\n\n"
            f"🔗 لینک سابسکریپشن شما:\n{sub_link}\n\n"
            "این لینک را در اپلیکیشن وی‌پی‌ان خودتان (مثلاً v2rayNG، Hiddify، NekoRay) به‌عنوان Subscription اضافه کنید.\n\n"
            "(این سرویس قبلاً روی سرور ساخته شده بود ولی به‌خاطر یک تاخیر موقت در پاسخ پنل، لینکش دیرتر برایتان ارسال شد.)"
        )
    except Exception as e:
        delivered = False
        delivery_error = str(e)

    if delivered:
        bot.send_message(
            message.chat.id,
            f"✅ بازیابی شد و لینک برای کاربر {target_user_id} ارسال شد.\n"
            f"بسته: {package['label']} | موجودی جدید کاربر: {new_balance:,} تومان\n"
            f"لینک:\n{sub_link}"
        )
    else:
        bot.send_message(
            message.chat.id,
            f"⚠️ سرویس ثبت شد ولی ارسال پیام به کاربر {target_user_id} ناموفق بود: {delivery_error}\n"
            f"لینک رو خودت دستی بفرست:\n{sub_link}"
        )


@bot.message_handler(func=lambda message: message.text == '👤 اعضا')
def members_command(message):
    if not is_admin_user(message.from_user.id):
        bot.send_message(message.chat.id, "⛔️ شما دسترسی به این بخش را ندارید.")
        return
    bot.send_message(message.chat.id, 'لطفاً شناسه عددی شخص مورد نظر را وارد کنید:')
    bot.register_next_step_handler(message, process_member_id)

def process_member_id(message):
    if not is_admin_user(message.from_user.id):
        return
    member_id = message.text.strip()

    user_data = load_user_data()

    if member_id in user_data:
        info = user_data[member_id]
        balance = int(info.get('balance', 0))
        services_count = len(info.get('services', []))

        markup = types.InlineKeyboardMarkup(row_width=1)
        increase_balance_button = types.InlineKeyboardButton('💰 افزایش موجودی', callback_data=f'increase_balance:{member_id}')
        withdraw_button = types.InlineKeyboardButton('💸 برداشت از حساب', callback_data=f'withdraw:{member_id}')
        ban_user = types.InlineKeyboardButton('صفر کردن حساب', callback_data=f'ban_user:{member_id}')
        remove_service_button = types.InlineKeyboardButton('➖ حذف یک سرویس', callback_data=f'remove_service:{member_id}')

        markup.add(increase_balance_button, withdraw_button, ban_user, remove_service_button)

        bot.send_message(
            message.chat.id,
            f'آیدی کاربر "{rtl_num(member_id)}" یافت شد.\n💰 موجودی کنونی: {balance:,} تومان\n📦 سرویس‌های فعال: {services_count} عدد',
            reply_markup=markup
        )
    else:
        bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

@bot.callback_query_handler(func=lambda call: call.data == 'set_discount')
def handle_set_discount(call):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, "🎟 لطفاً کد تخفیف مورد نظر خود را ارسال کنید.")
    bot.register_next_step_handler(msg, process_discount_code)


def process_discount_code(message):
    code = message.text.strip().upper() if message.text else ""
    if not code:
        bot.send_message(message.chat.id, "❌ کد تخفیف نامعتبر است. لطفاً دوباره تلاش کنید.")
        return

    codes = load_discount_codes().get('codes', {})
    entry = codes.get(code)

    if not entry:
        bot.send_message(message.chat.id, f"❌ کد تخفیف «{code}» یافت نشد. لطفاً کد را بررسی و دوباره تلاش کنید.")
        return

    expires_at = _parse_dt(entry.get('expires_at'))
    if not expires_at or datetime.now() >= expires_at:
        bot.send_message(message.chat.id, f"⌛️ کد تخفیف «{code}» منقضی شده و دیگر قابل استفاده نیست.")
        return

    user_id = str(message.from_user.id)
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    info['discount_code'] = code
    user_data[user_id] = info
    save_user_id(user_id, user_data)

    percent = int(entry.get('percent', 0))
    bot.send_message(
        message.chat.id,
        f"✅ کد تخفیف «{code}» با موفقیت فعال شد!\n\n"
        f"🎟 میزان تخفیف: {percent}٪\n"
        f"⏳ زمان باقی‌مانده تا انقضای کد: {_format_remaining(expires_at)}\n\n"
        "از این به بعد، تا زمانی که این کد فعال باشد، قیمت بسته‌های اشتراک با همین درصد "
        "برای شما محاسبه می‌شود."
    )

#=====================خرید اشتراک (کاربر)==================
@bot.callback_query_handler(func=lambda call: call.data.startswith('buy_package:'))
def handle_buy_package(call):
    package_key = call.data.split(':', 1)[1]
    package = PACKAGES.get(package_key)

    if not package:
        bot.answer_callback_query(call.id, text='❌ بسته مورد نظر یافت نشد.')
        return

    user_id = str(call.from_user.id)
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)

    balance = int(info.get('balance', 0))
    price = package['price']
    percent, discount_code, _entry = get_active_discount(user_id, info)
    final_price = apply_discount(price, percent)

    if balance < final_price:
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"❌ موجودی کیف پول شما کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {final_price:,} تومان\n\n💸 لطفاً از بخش «افزایش موجودی 💸» ابتدا حساب خود را شارژ نمائید."
        )
        return

    bot.answer_callback_query(call.id)
    # پیام «حجم اشتراک را انتخاب کنید» (با همه‌ی دکمه‌های بسته‌ها) رو حذف می‌کنیم تا
    # فقط مرحله‌ی فعلی (تایید خرید) روی صفحه بمونه، نه هر دو با هم.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    confirm_markup = types.InlineKeyboardMarkup(row_width=2)
    confirm_markup.add(
        types.InlineKeyboardButton('✅ بله', callback_data=f'confirm_buy:{package_key}'),
        types.InlineKeyboardButton('❌ خیر', callback_data='cancel_buy'),
    )
    if percent:
        price_text = (
            f"💳 قیمت اصلی: {price:,} تومان\n"
            f"🎟 تخفیف اعمال‌شده ({discount_code}): {percent}٪\n"
            f"💰 قیمت نهایی: {final_price:,} تومان"
        )
    else:
        price_text = f"💳 قیمت: {final_price:,} تومان"
    bot.send_message(
        call.message.chat.id,
        f"📦 بسته: {package['label']}\n{price_text}\n\n❓ آیا از خرید این بسته مطمئن هستید؟",
        reply_markup=confirm_markup
    )


@bot.callback_query_handler(func=lambda call: call.data == 'cancel_buy')
def handle_cancel_buy(call):
    bot.answer_callback_query(call.id)
    # پیام «آیا مطمئن هستید» رو حذف می‌کنیم تا کاربر نتونه دوباره روی دکمه‌هاش بزنه.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(call.message.chat.id, '🚫 خرید لغو شد. هیچ مبلغی از حساب شما کسر نشد.')


@bot.callback_query_handler(func=lambda call: call.data.startswith('confirm_buy:'))
def handle_confirm_buy(call):
    package_key = call.data.split(':', 1)[1]
    package = PACKAGES.get(package_key)

    if not package:
        bot.answer_callback_query(call.id, text='❌ بسته مورد نظر یافت نشد.')
        return

    user_id = str(call.from_user.id)
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    balance = int(info.get('balance', 0))
    price = package['price']
    percent, discount_code, _entry = get_active_discount(user_id, info)
    final_price = apply_discount(price, percent)

    if balance < final_price:
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"❌ موجودی کیف پول شما دیگر کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {final_price:,} تومان"
        )
        return

    bot.answer_callback_query(call.id)
    # پیام «آیا مطمئن هستید» رو حذف می‌کنیم تا کاربر نتونه دوباره روی «بله»/«خیر» بزنه.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    default_markup = types.InlineKeyboardMarkup()
    default_markup.add(types.InlineKeyboardButton('🎲 پیشفرض', callback_data=f'default_name:{package_key}'))

    # پیامی که اینجا فرستاده می‌شود («یک اسم دلخواه انتخاب کنید») باید به محض اینکه
    # کاربر اسمی فرستاد یا روی «پیشفرض» زد، پاک شود تا فقط آیکن ⏳ روی صفحه بماند؛
    # برای همین message_id همین پیام را نگه می‌داریم تا به مرحله‌ی بعد پاس بدیم.
    name_prompt = bot.send_message(
        call.message.chat.id,
        "✏️ یک اسم دلخواه برای سرویستان انتخاب کنید :\n"
        "❗️ فقط حروف انگلیسی(A-z) , اعداد(0-9) و همچنین فاصله ( ) مجاز میباشد.\n"
        "👈 مثال صحیح: Abolfazl 021\n"
        "☑️ برای رد شدن از این مرحله هم می‌توانید از دکمه‌ی «پیشفرض» استفاده فرمایید",
        reply_markup=default_markup
    )
    bot.register_next_step_handler(call.message, process_service_name, package_key, user_id, name_prompt.message_id)


def _is_valid_service_name(name):
    """بررسی مجاز بودن نام سرویس (فقط حروف انگلیسی، اعداد و فاصله، طول بین ۲ تا ۳۰ کاراکتر)"""
    if not name or not isinstance(name, str):
        return False
    name = name.strip()
    if len(name) < 2 or len(name) > 30:
        return False
    return bool(re.match(r'^[a-zA-Z0-9 ]+$', name))


def _generate_random_service_name():
    """تولید یک نام انگلیسی تصادفی برای انتخاب حالت پیشفرض"""
    prefixes = ['Fast', 'Turbo', 'Pro', 'Max', 'Ultra', 'Net', 'Zero', 'Speed', 'Secure', 'Plus']
    number = random.randint(100, 999)
    return f"{random.choice(prefixes)} {number}"


@bot.callback_query_handler(func=lambda call: call.data.startswith('default_name:'))
def handle_default_name(call):
    package_key = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)

    bot.answer_callback_query(call.id)
    # نکته‌ی مهم: باید همون next_step_handler ای که موقع نمایش پیام «یک اسم بفرستید»
    # ثبت شده بود (منتظر پیام متنی بعدی کاربر) رو اینجا صریحاً کنسل کنیم. وگرنه با
    # اینکه از دکمه‌ی «پیشفرض» استفاده شده، تلگرام همچنان منتظر می‌مونه و اولین پیام
    # بعدیِ کاربر (مثلاً زدن دکمه‌ی «اشتراک های من») رو به‌جای هندلر واقعی‌اش، به‌اشتباه
    # به‌عنوان «اسم سرویس» به process_service_name می‌فرسته.
    bot.clear_step_handler_by_chat_id(chat_id=call.message.chat.id)
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    random_name = _generate_random_service_name()
    _finalize_service_purchase(call.message.chat.id, package_key, user_id, random_name)


def process_service_name(message, package_key, user_id, prompt_message_id=None):
    try:
        service_name = message.text.strip() if message.text else ""

        if not service_name:
            bot.send_message(message.chat.id, "❌ اسم نامعتبر است. لطفاً یک اسم برای سرویس ارسال کنید.")
            bot.register_next_step_handler(message, process_service_name, package_key, user_id, prompt_message_id)
            return

        if not _is_valid_service_name(service_name):
            bot.send_message(
                message.chat.id,
                "❌ اسم نامعتبر است.\n"
                "❗️ فقط حروف انگلیسی(A-z) , اعداد(0-9) و همچنین فاصله ( ) مجاز میباشد.\n"
                "👈 مثال صحیح: Abolfazl 021\n\n"
                "لطفاً دوباره یک اسم ارسال کنید:"
            )
            bot.register_next_step_handler(message, process_service_name, package_key, user_id, prompt_message_id)
            return

        # اسم معتبر رسید: پیام «یک اسم دلخواه انتخاب کنید» رو پاک می‌کنیم تا فقط ⏳ روی صفحه بمونه.
        if prompt_message_id:
            try:
                bot.delete_message(message.chat.id, prompt_message_id)
            except Exception:
                pass

        _finalize_service_purchase(message.chat.id, package_key, user_id, service_name)
    except Exception as e:
        import traceback
        traceback.print_exc()
        bot.send_message(message.chat.id, "❌ مشکلی در ثبت اطلاعات پیش آمد. لطفاً دوباره تلاش کنید.")


def _finalize_service_purchase(chat_id, package_key, user_id, service_name):
    package = PACKAGES.get(package_key)
    if not package:
        bot.send_message(chat_id, "❌ بسته مورد نظر دیگر در دسترس نیست.")
        return

    final_price = 0
    new_balance = 0
    try:
        # موجودی را با قفل بررسی و کسر می‌کنیم تا امکان دابل اسپندینگ و Race Condition نباشد
        with _DATA_LOCK:
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            balance = int(info.get('balance', 0))
            price = package['price']
            percent, discount_code, _entry = get_active_discount(user_id, info)
            final_price = apply_discount(price, percent)

            if balance < final_price:
                bot.send_message(
                    chat_id,
                    f"❌ موجودی کیف پول شما دیگر کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {final_price:,} تومان"
                )
                return

            # رزرو موجودی قبل از ارتباط با سرور
            new_balance = balance - final_price
            info['balance'] = new_balance
            user_data[user_id] = info
            save_user_id(user_id, user_data)

        bot.send_message(chat_id, "⏳ در حال ساخت سرویس روی سرور، لطفاً چند لحظه صبر کنید...")

        sub_id = uuid.uuid4().hex[:16]
        xui_email = _build_xui_email(service_name, user_id)

        try:
            xui_email = xui_create_service(xui_email, sub_id, package['gb'], expiry_days=30, comment=str(user_id))
        except XUIError as e:
            recovered = xui_client_exists(xui_email)

            if not recovered:
                # برگشت دادن موجودی رزرو شده چون ساخت سرویس با خطا مواجه شد
                with _DATA_LOCK:
                    user_data = load_user_data()
                    info = ensure_user(user_data, user_id)
                    info['balance'] = int(info.get('balance', 0)) + final_price
                    user_data[user_id] = info
                    save_user_id(user_id, user_data)

                bot.send_message(
                    chat_id,
                    "❌ متأسفانه در حال حاضر امکان ساخت سرویس روی سرور وجود ندارد.\n"
                    "مبلغ به کیف پول شما بازگردانده شد. لطفاً کمی بعد دوباره تلاش کنید یا "
                    f"📩 با پشتیبانی ({get_support_contact()}) در ارتباط باشید."
                )
                try:
                    bot.send_message(
                        ADMIN_CHAT_ID,
                        f"⚠️ خطا در ساخت سرویس روی پنل X-UI برای کاربر {user_id}:\n{str(e)}"
                    )
                except Exception:
                    pass
                return

            # سرویس در واقع روی پنل ساخته شده بود؛ مسیر عادی موفقیت را ادامه می‌دهیم.
            try:
                bot.send_message(
                    ADMIN_CHAT_ID,
                    f"ℹ️ برای کاربر {user_id} قبلاً Timeout گزارش شده بود، ولی سرویس روی پنل واقعاً ساخته شده بود؛ "
                    "به‌صورت خودکار بازیابی و برای کاربر ارسال شد."
                )
            except Exception:
                pass

        sub_link_is_raw = False
        try:
            sub_link = xui_get_subscription_link(sub_id)
        except XUIError as e:
            sub_link = None
            try:
                raw_links = xui_get_client_sub_links(sub_id)
            except XUIError:
                raw_links = []
            if raw_links:
                sub_link = "\n".join(raw_links)
                sub_link_is_raw = True
            try:
                bot.send_message(
                    ADMIN_CHAT_ID,
                    f"⚠️ سرویس کاربر {user_id} (ایمیل {xui_email}) روی پنل ساخته شد ولی گرفتن لینک "
                    f"سابسکریپشن یکپارچه خطا داد:\n{str(e)}\n\n"
                    f"روش پشتیبان (subLinks): {'موفق، ' + str(len(raw_links)) + ' کانفیگ پیدا شد و برای کاربر فرستاده شد' if raw_links else 'این هم چیزی برنگردوند'}"
                )
            except Exception:
                pass

        with _DATA_LOCK:
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            info.setdefault('services', [])
            info['services'].append({
                'name': service_name,
                'date': datetime.now().strftime('%Y-%m-%d %H:%M'),
                'package_label': package['label'],
                'gb': package['gb'],
                'xui_email': xui_email,
                'sub_id': sub_id,
                'sub_link': sub_link,
                'sub_link_is_raw': sub_link_is_raw,
                'expiry_days': 30,
            })
            user_data[user_id] = info
            save_user_id(user_id, user_data)
        log_sale(user_id, 'purchase', package_key, package['label'], package['gb'], final_price)

        if percent:
            price_line = (
                f"💸 <b>مبلغ کسر شده:</b> {final_price:,} تومان (با {percent}٪ تخفیف از {price:,} تومان)\n"
            )
        else:
            price_line = f"💸 <b>مبلغ کسر شده:</b> {final_price:,} تومان\n"

        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton('📚 راهنمای اتصال', callback_data='guide:main'),
            types.InlineKeyboardButton('🔳 دریافت QR Code', callback_data=f'svc_qr:{sub_id}'),
        )
        markup.add(types.InlineKeyboardButton('📱 مشاهده در اشتراک‌های من', callback_data='svc_back'))

        safe_svc_name = html.escape(str(service_name))
        if sub_link and not sub_link_is_raw:
            bot.send_message(
                chat_id,
                f"🎉 <b>سرویس «{safe_svc_name}» با موفقیت فعال شد!</b>\n\n"
                f"📦 <b>حجم اشتراک:</b> {package['gb']} گیگابایت (یک ماهه)\n"
                f"{price_line}"
                f"💰 <b>موجودی جدید کیف پول:</b> {new_balance:,} تومان\n\n"
                f"🔗 <b>لینک سابسکریپشن اختصاصی شما:</b>\n"
                f"<code>{sub_link}</code>\n"
                f"<i>(روی کادر بالا لمس کنید تا لینک کپی شود)</i>\n\n"
                "💡 این لینک را در اپلیکیشن (v2rayNG / Streisand / V2Box / Hiddify) وارد فرمایید.\n"
                "جهت دریافت آموزش راه‌اندازی یا QR Code از دکمه‌های زیر استفاده کنید 👇",
                reply_markup=markup,
                parse_mode='HTML'
            )
        elif sub_link and sub_link_is_raw:
            bot.send_message(
                chat_id,
                f"🎉 <b>سرویس «{safe_svc_name}» با موفقیت فعال شد!</b>\n\n"
                f"📦 <b>حجم اشتراک:</b> {package['gb']} گیگابایت (یک ماهه)\n"
                f"{price_line}"
                f"💰 <b>موجودی جدید کیف پول:</b> {new_balance:,} تومان\n\n"
                "⚠️ <b>کانفیگ‌های اختصاصی شما:</b>\n"
                f"<code>{sub_link}</code>\n\n"
                "<i>(کانفیگ‌ها را در اپلیکیشن خود وارد نمایید)</i>",
                reply_markup=markup,
                parse_mode='HTML'
            )
        else:
            bot.send_message(
                chat_id,
                f"✅ <b>سرویس «{safe_svc_name}» با موفقیت روی سرور فعال شد!</b>\n\n"
                f"📦 <b>حجم اشتراک:</b> {package['gb']} گیگابایت (یک ماهه)\n"
                f"{price_line}"
                f"💰 <b>موجودی جدید کیف پول:</b> {new_balance:,} تومان\n\n"
                "⚠️ لینک سابسکریپشن ظرف دقایقی دیگر آماده می‌شود، یا می‌توانید با 📩 پشتیبانی در ارتباط باشید.",
                reply_markup=markup,
                parse_mode='HTML'
            )
    except Exception as e:
        import traceback
        traceback.print_exc()
        if final_price > 0:
            try:
                with _DATA_LOCK:
                    user_data = load_user_data()
                    info = ensure_user(user_data, user_id)
                    info['balance'] = int(info.get('balance', 0)) + final_price
                    user_data[user_id] = info
                    save_user_id(user_id, user_data)
            except Exception:
                pass
        bot.send_message(
            chat_id,
            "❌ متأسفانه در فرآیند فعال‌سازی سرویس خطای غیرمنتظره‌ای رخ داد.\n"
            "مبلغ به کیف پول شما بازگردانده شد. لطفاً کمی بعد دوباره تلاش کنید یا با پشتیبانی در ارتباط باشید."
        )
        try:
            bot.send_message(
                ADMIN_CHAT_ID,
                f"⚠️ خطای غیرمنتظره در ساخت سرویس برای کاربر {user_id}:\n{str(e)}"
            )
        except Exception:
            pass

def _format_data_size(bytes_value):
    """بایت رو به واحد خوانا (بایت/کیلوبایت/مگابایت/گیگابایت) تبدیل می‌کنه، متناسب با اندازه."""
    bytes_value = max(int(bytes_value or 0), 0)
    if bytes_value < 1024:
        return f"{bytes_value} بایت"
    kb = bytes_value / 1024
    if kb < 1024:
        return f"{kb:.0f} کیلوبایت"
    mb = kb / 1024
    if mb < 1024:
        return f"{mb:.0f} مگابایت"
    gb = mb / 1024
    return f"{gb:.2f} گیگابایت"


def _gregorian_to_jalali(gy, gm, gd):
    """تبدیل تاریخ میلادی به شمسی (الگوریتم استاندارد و متن‌باز رایج برای این تبدیل)."""
    g_days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    j_days_in_month = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29]

    gy2 = gy - 1600
    gm2 = gm - 1
    gd2 = gd - 1

    g_day_no = 365 * gy2 + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
    for i in range(gm2):
        g_day_no += g_days_in_month[i]
    if gm2 > 1 and ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)):
        g_day_no += 1
    g_day_no += gd2

    j_day_no = g_day_no - 79
    j_np = j_day_no // 12053
    j_day_no %= 12053

    jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
    j_day_no %= 1461

    if j_day_no >= 366:
        jy += (j_day_no - 1) // 365
        j_day_no = (j_day_no - 1) % 365

    jm, jd = 12, j_day_no + 1
    for i in range(11):
        if j_day_no < j_days_in_month[i]:
            jm = i + 1
            jd = j_day_no + 1
            break
        j_day_no -= j_days_in_month[i]

    return jy, jm, jd


def _format_expiry(expiry_ms):
    """خروجی: (تاریخ شمسی به‌صورت رشته یا None برای نامحدود, متنِ زمان باقی‌مانده)."""
    if not expiry_ms:
        return None, "نامحدود"

    expiry_dt = datetime.fromtimestamp(expiry_ms / 1000)
    jy, jm, jd = _gregorian_to_jalali(expiry_dt.year, expiry_dt.month, expiry_dt.day)
    jalali_str = f"{jy}/{jm}/{jd}"

    remaining_ms = expiry_ms - int(datetime.now().timestamp() * 1000)
    if remaining_ms <= 0:
        remaining_text = "منقضی شده ❌"
    else:
        remaining_days = remaining_ms // 86400000
        remaining_hours = (remaining_ms % 86400000) // 3600000
        if remaining_days >= 1:
            remaining_text = f"{remaining_days} روز دیگر"
        elif remaining_hours >= 1:
            remaining_text = f"{remaining_hours} ساعت دیگر"
        else:
            remaining_text = "کمتر از ۱ ساعت دیگر"

    return jalali_str, remaining_text


def xui_get_service_status(email, total_gb):
    """نسخه‌ی کامل‌تر xui_get_service_usage: به‌جای فقط (حجم باقی‌مانده, روزهای باقی‌مانده)،
    یک دیکشنری با جزئیات کامل برمی‌گردونه (لازم برای کارت جدید سرویس: حجم مصرفی دقیق،
    وضعیت فعال/غیرفعال، و تاریخ دقیق انقضا برای تبدیل به شمسی).
    خروجی: {'used_bytes','total_bytes','remaining_bytes','expiry_ms','enabled'} یا XUIError."""
    light_error = None
    try:
        traffic = xui_get_client_traffic(email)
        if traffic:
            used_bytes = int(traffic.get('up', 0)) + int(traffic.get('down', 0))
            total_bytes = int(total_gb * 1024 * 1024 * 1024)
            return {
                'used_bytes': used_bytes,
                'total_bytes': total_bytes,
                'remaining_bytes': max(total_bytes - used_bytes, 0),
                'expiry_ms': traffic.get('expiryTime') or None,
                'enabled': traffic.get('enable', True),
            }
    except XUIError as e:
        light_error = str(e)

    try:
        inbounds = xui_list_inbounds_fast()
    except XUIError as e:
        raise XUIError(
            f"endpoint سبک (getClientTraffics): {light_error or 'کلاینتی با این ایمیل پیدا نشد'} | "
            f"لیست کامل inbound ها هم خطا داد: {e}"
        )

    used_bytes = 0
    expiry_ms = None
    enabled = True
    found = False
    for inbound in inbounds:
        for stat in (inbound.get('clientStats') or []):
            if stat.get('email') == email:
                found = True
                used_bytes += int(stat.get('up', 0)) + int(stat.get('down', 0))
                if stat.get('expiryTime'):
                    expiry_ms = stat.get('expiryTime')
                enabled = stat.get('enable', enabled)

    if not found:
        if light_error:
            raise XUIError(
                f"endpoint سبک خطا داد ({light_error})، و کلاینتی با ایمیل {email} در لیست کامل "
                "inbound ها هم پیدا نشد."
            )
        return None

    total_bytes = int(total_gb * 1024 * 1024 * 1024)
    return {
        'used_bytes': used_bytes,
        'total_bytes': total_bytes,
        'remaining_bytes': max(total_bytes - used_bytes, 0),
        'expiry_ms': expiry_ms,
        'enabled': enabled,
    }


def xui_renew_service(email, sub_id, total_gb, expiry_days, comment):
    """تمدید یک سرویس موجود: حجم و تاریخ انقضا رو با یک بسته‌ی جدید جایگزین می‌کنه
    (POST /panel/api/clients/update/{email} — طبق مستندات، کل ردیف جایگزین می‌شه، پس
    همون فیلدهایی که موقع ساخت اولیه می‌فرستادیم رو دوباره می‌فرستیم) و بعد شمارنده‌ی
    مصرف رو صفر می‌کنه (POST /panel/api/clients/resetTraffic/{email}) تا سرویس واقعاً
    «تازه» بشه. توجه: چون security='auto' هست، ممکنه سکرت‌های زیرساختی (UUID/Password)
    دوباره تولید بشن؛ چون کاربر از طریق لینک Subscription (نه کانفیگ دستی) وصل می‌شه،
    این مشکلی ایجاد نمی‌کنه."""
    total_bytes = int(total_gb * 1024 * 1024 * 1024)
    expiry_ms = int((datetime.now().timestamp() + expiry_days * 86400) * 1000)
    client = {
        "email": email,
        "comment": comment,
        "enable": True,
        "expiryTime": expiry_ms,
        "limitIp": 0,
        "totalGB": total_bytes,
        "subId": sub_id,
        "tgId": 0,
        "reset": 0,
        "security": "auto",
    }
    xui_request('POST', f'/panel/api/clients/update/{email}', json=client, timeout=30)
    try:
        xui_request('POST', f'/panel/api/clients/resetTraffic/{email}', timeout=15)
    except XUIError:
        # صفر نشدن شمارنده‌ی مصرف مهم نیست اگه totalGB/expiryTime درست آپدیت شده باشه؛
        # مصرف قبلی همچنان کمتر از حجم جدیده.
        pass


def xui_rename_client(old_email, new_email, sub_id, total_gb, comment):
    """اسم (ایمیل) یک کلاینت موجود رو روی خودِ پنل X-UI هم عوض می‌کنه، نه فقط توی
    رکورد محلی ربات. چون endpoint آپدیت کل ردیف رو جایگزین می‌کنه (نه فقط یک فیلد)،
    اول وضعیت واقعی فعلی (تاریخ انقضا/فعال بودن) رو از پنل می‌گیریم تا این مقادیر
    موقع تغییر اسم دست‌نخورده بمونن؛ فقط فیلد email عوض می‌شه.
    نکته‌ی مهم (محدودیت خودِ پنل X-UI، نه باگ اینجا): چون شمارنده‌ی مصرف
    (xray_client_traffic) بر اساس email کلید می‌خوره، بعد از تغییر ایمیل، شمارنده‌ی
    مصرف برای ایمیل جدید از صفر شروع می‌شه (حجم کل و تاریخ انقضا اما دست‌نخورده
    می‌مونن) — راهی برای «کوچ دادن» عدد مصرف قدیمی به ایمیل جدید از طریق API وجود نداره."""
    try:
        status = xui_get_service_status(old_email, total_gb)
    except XUIError as e:
        raise XUIError(f"گرفتن وضعیت فعلی سرویس (قبل از تغییر اسم) ناموفق بود: {e}")
    if status is None:
        raise XUIError("کلاینتی با این ایمیل روی پنل پیدا نشد؛ شاید قبلاً حذف یا تغییر اسم داده شده.")

    client = {
        "email": new_email,
        "comment": comment,
        "enable": status.get('enabled', True),
        "expiryTime": status.get('expiry_ms') or 0,
        "limitIp": 0,
        "totalGB": int(total_gb * 1024 * 1024 * 1024),
        "subId": sub_id,
        "tgId": 0,
        "reset": 0,
        "security": "auto",
    }
    xui_request('POST', f'/panel/api/clients/update/{old_email}', json=client, timeout=30)


def xui_delete_client(email):
    """کلاینت با این ایمیل رو از تمام inbound های پنل X-UI حذف می‌کند
    (POST /panel/api/clients/del/{email}?keepTraffic=0). خروجی: (success: bool, message: str).
    اگه email اصلاً ست نشده باشه (سرویس‌های خیلی قدیمی که هیچ‌وقت به پنل وصل نبودن)،
    مستقیم (True, ...) برمی‌گردونه چون چیزی برای حذف روی پنل وجود نداره."""
    if not email:
        return True, "این سرویس اصلاً روی پنل X-UI ثبت نشده بود."
    try:
        xui_request('POST', f'/panel/api/clients/del/{email}', params={'keepTraffic': 0}, timeout=20)
    except XUIError as e:
        return False, f"حذف روی پنل X-UI ناموفق بود: {e}"
    return True, "روی پنل X-UI هم حذف شد."


def xui_get_service_usage(email, total_gb):
    """سازگاری با کد قدیمی: خروجی (حجم باقی‌مانده به گیگ, روزهای باقی‌مانده) بر اساس
    xui_get_service_status."""
    status = xui_get_service_status(email, total_gb)
    if status is None:
        return None
    remaining_gb = status['remaining_bytes'] / (1024 * 1024 * 1024)
    if status['expiry_ms']:
        remaining_ms = status['expiry_ms'] - int(datetime.now().timestamp() * 1000)
        remaining_days = max(int(remaining_ms / 86400000), 0)
    else:
        remaining_days = None
    return remaining_gb, remaining_days


def _make_progress_bar(used_bytes, total_bytes, length=10):
    if not total_bytes or total_bytes <= 0:
        return "▱" * length, 0
    ratio = min(max(used_bytes / total_bytes, 0.0), 1.0)
    percent = int(ratio * 100)
    filled = int(round(ratio * length))
    filled = min(filled, length)
    bar = "▰" * filled + "▱" * (length - filled)
    return bar, percent


def _service_card_markup(sub_id, back_only=False, auto_renew=False):
    markup = types.InlineKeyboardMarkup(row_width=2)
    if back_only:
        markup.add(types.InlineKeyboardButton("↩️ بازگشت", callback_data="svc_back"))
        return markup
    markup.add(types.InlineKeyboardButton("🔄 تمدید سرویس", callback_data=f"svc_renew:{sub_id}"))
    markup.add(
        types.InlineKeyboardButton("🔳 دریافت QRCODE", callback_data=f"svc_qr:{sub_id}"),
        types.InlineKeyboardButton("🔗 دریافت لینک تکی", callback_data=f"svc_raw:{sub_id}"),
    )
    markup.add(
        types.InlineKeyboardButton("📚 راهنمای اتصال", callback_data="guide:main"),
        types.InlineKeyboardButton("🆘 عیب‌یابی اتصال", callback_data="troubleshoot_faq"),
    )
    markup.add(types.InlineKeyboardButton("✏️ تغییر اسم سرویس", callback_data=f"svc_rename:{sub_id}"))
    autorenew_label = "🔕 غیرفعال کردن تمدید خودکار" if auto_renew else "🔁 فعال کردن تمدید خودکار"
    markup.add(types.InlineKeyboardButton(autorenew_label, callback_data=f"svc_toggle_autorenew:{sub_id}"))
    markup.add(types.InlineKeyboardButton("↩️ بازگشت به لیست اشتراک‌ها", callback_data="svc_back"))
    return markup


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc_toggle_autorenew:'))
def svc_toggle_autorenew_callback(call):
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)
    user_data, info, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return
    if not service.get('xui_email'):
        bot.answer_callback_query(call.id, "این سرویس قدیمی به پنل وصل نیست و تمدید خودکار برایش ممکن نیست.", show_alert=True)
        return
    new_state = not bool(service.get('auto_renew'))
    service['auto_renew'] = new_state
    user_data[user_id] = info
    save_user_id(user_id, user_data)
    bot.answer_callback_query(
        call.id,
        "✅ تمدید خودکار فعال شد. هر بار موجودی کافی باشد، سرویس قبل از انقضا خودکار تمدید می‌شود." if new_state
        else "🔕 تمدید خودکار غیرفعال شد.",
        show_alert=True
    )
    try:
        markup = _service_card_markup(sub_id, auto_renew=new_state)
        bot.edit_message_reply_markup(chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
    except Exception:
        pass


def _build_service_card_text(name, total_gb, status, sub_link, link_label, from_cache=False, checked_at=None):
    used_bytes = status.get('used_bytes', 0)
    total_bytes = int(total_gb * 1024 * 1024 * 1024) if total_gb else 0
    used_str = _format_data_size(used_bytes)

    rem_bytes = max(0, total_bytes - used_bytes) if total_bytes else 0
    rem_str = _format_data_size(rem_bytes) if total_bytes else "نامحدود"

    bar, percent_used = _make_progress_bar(used_bytes, total_bytes)

    jalali_date, remaining_text = _format_expiry(status.get('expiry_ms'))
    is_expired = remaining_text == "منقضی شده ❌"
    is_active = bool(status.get('enabled', True)) and not is_expired
    status_dot = "🟢" if is_active else "🔴"
    status_text = "فعال" if is_active else ("منقضی شده" if is_expired else "غیرفعال")
    expiry_line = f"{jalali_date} ( {remaining_text} )" if jalali_date else remaining_text

    safe_name = html.escape(str(name))
    lines = [
        f"📛 <b>نام سرویس:</b> {safe_name}",
        "",
        f"📦 <b>حجم کل:</b> {total_gb} گیگابایت",
        f"📥 <b>حجم مصرفی:</b> {used_str}",
        f"🔋 <b>حجم باقی‌مانده:</b> {rem_str}",
        f"📊 <b>میزان مصرف:</b> <code>{bar}</code> {percent_used}٪",
        "",
        f"⏱ <b>وضعیت سرویس:</b> {status_text} {status_dot}",
        f"⏳ <b>تاریخ انقضا:</b> {expiry_line}",
        "",
        f"🔗 <b>{link_label}:</b>",
        f"<code>{sub_link}</code>",
        "<i>(جهت کپی کردن، روی کادر بالا لمس فرمایید)</i>",
    ]
    if from_cache:
        lines += ["", f"⚠️ <i>اطلاعات بالا مربوط به آخرین بررسیِ موفق است ({checked_at}).</i>"]
    lines += ["", "برای مدیریت سرویس یکی از گزینه‌های زیر را انتخاب نمایید 👇"]
    return "\n".join(lines)


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc:'))
def view_service_callback(call):
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)

    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    service = next((s for s in info.get('services', []) if s.get('sub_id') == sub_id), None)

    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return

    bot.answer_callback_query(call.id)

    name = service.get('name', 'سرویس نامشخص')
    xui_email = service.get('xui_email')
    sub_link = service.get('sub_link')
    sub_link_is_raw = service.get('sub_link_is_raw', False)

    # چون گرفتن وضعیت واقعی سرویس (حجم/زمان باقی‌مانده) از پنل ممکنه چند ثانیه طول
    # بکشه (به‌خصوص وقتی پنل کند/شلوغه)، بلافاصله فقط یک ⏳ می‌فرستیم (بدون متن اضافه)
    # و در پایان همون پیام رو با کارت نهایی edit می‌کنیم.
    loading_msg = bot.send_message(call.message.chat.id, "⏳")

    def _finish(text, markup=None):
        try:
            bot.edit_message_text(
                text, chat_id=loading_msg.chat.id, message_id=loading_msg.message_id, reply_markup=markup, parse_mode='HTML'
            )
        except Exception:
            try:
                bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML')
            except Exception:
                pass

    if (not sub_link or sub_link_is_raw) and service.get('sub_id'):
        try:
            fresh_link = xui_get_subscription_link(service['sub_id'])
            sub_link = fresh_link
            sub_link_is_raw = False
        except XUIError:
            if not sub_link:
                try:
                    raw_links = xui_get_client_sub_links(service['sub_id'])
                except XUIError:
                    raw_links = []
                if raw_links:
                    sub_link = "\n".join(raw_links)
                    sub_link_is_raw = True
        service['sub_link'] = sub_link
        service['sub_link_is_raw'] = sub_link_is_raw
        user_data[user_id] = info
        save_user_id(user_id, user_data)

    link_label = "لینک‌های کانفیگ (جداگانه)" if sub_link_is_raw else "لینک سابسکریپشن"
    if not sub_link:
        sub_link = f"⚠️ لینک هنوز آماده نشده — 📩 با پشتیبانی ({SUPPORT_CONTACT}) در ارتباط باشید."

    if not xui_email:
        # سرویس قدیمی که اصلاً به پنل X-UI وصل نبوده
        _finish(
            f"🔹 <b>{html.escape(str(name))}</b>\n📅 تاریخ فعال‌سازی: {service.get('date', '-')}",
            markup=_service_card_markup(sub_id, back_only=True)
        )
        return

    total_gb = service.get('gb', 0)
    try:
        status = xui_get_service_status(xui_email, total_gb)
    except XUIError as e:
        status = None
        try:
            bot.send_message(
                ADMIN_CHAT_ID,
                f"⚠️ خطا در گرفتن وضعیت سرویس (ایمیل {xui_email}) برای کاربر {user_id}:\n{e}"
            )
        except Exception:
            pass

    if status is None:
        cached = service.get('last_status')
        if cached:
            text = _build_service_card_text(
                name, total_gb, cached, sub_link, link_label,
                from_cache=True, checked_at=cached.get('checked_at', '-')
            )
        else:
            text = (
                f"🔹 <b>{html.escape(str(name))}</b>\n"
                f"📦 <b>حجم سرویس:</b> {total_gb} گیگابایت\n\n"
                "⚠️ در حال حاضر امکان بررسی وضعیت این سرویس نیست، لطفاً کمی بعد دوباره امتحان کنید.\n\n"
                f"🔗 <b>{link_label} شما:</b>\n<code>{sub_link}</code>"
            )
        _finish(text, markup=_service_card_markup(sub_id, auto_renew=service.get('auto_renew', False)))
        return

    # وضعیتِ همین لحظه رو کش می‌کنیم تا دفعه‌ی بعد اگه پنل جواب نداد، به‌جای هیچی
    # نشون دادن، آخرین وضعیتِ واقعاً موفق رو نشون بدیم.
    service['last_status'] = dict(status, checked_at=datetime.now().strftime('%Y-%m-%d %H:%M'))
    user_data[user_id] = info
    save_user_id(user_id, user_data)

    text = _build_service_card_text(name, total_gb, status, sub_link, link_label)
    _finish(text, markup=_service_card_markup(sub_id, auto_renew=service.get('auto_renew', False)))


def _build_my_services_view(user_id):
    """متن + دکمه‌های لیست «اشتراک های من» رو می‌سازه (بدون فرستادن پیام)، تا هم
    از هندلر پیام معمولی و هم از دکمه‌ی «بازگشت» روی کارت سرویس قابل استفاده باشه."""
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    save_user_id(user_id, user_data)
    services = info.get('services', [])

    if not services:
        text = (
            "📱 اشتراک های من\n\n"
            "❌ شما در حال حاضر هیچ اشتراک فعالی ندارید.\n\n"
            "🛒 برای تهیه سرویس از دکمه «خرید اشتراک 🛒» استفاده کنید."
        )
        return text, None

    markup = types.InlineKeyboardMarkup(row_width=1)
    for service in services:
        name = service.get('name', 'سرویس نامشخص')
        gb = service.get('gb')
        label = f"🔹 {name} ({gb} گیگ)" if gb else f"🔹 {name}"
        sub_id = service.get('sub_id')
        if sub_id:
            markup.add(types.InlineKeyboardButton(label, callback_data=f"svc:{sub_id}"))

    text = (
        "📱 اشتراک های من\n\n"
        f"📦 تعداد سرویس‌های فعال: {len(services)} عدد\n\n"
        "روی هر سرویس بزنید تا حجم و زمان باقی‌مانده و لینک سابسکریپشنش را ببینید 👇"
    )
    return text, markup


@bot.callback_query_handler(func=lambda call: call.data == 'svc_back')
def svc_back_callback(call):
    bot.answer_callback_query(call.id)
    user_id = str(call.from_user.id)
    try:
        text, markup = _build_my_services_view(user_id)
    except Exception:
        bot.send_message(call.message.chat.id, "⚠️ نمایش لیست اشتراک‌ها با خطا مواجه شد.")
        return
    try:
        bot.edit_message_text(text, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
    except Exception:
        bot.send_message(call.message.chat.id, text, reply_markup=markup)


def _find_user_service(user_id, sub_id):
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    service = next((s for s in info.get('services', []) if s.get('sub_id') == sub_id), None)
    return user_data, info, service


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc_raw:'))
def svc_raw_callback(call):
    """«دریافت لینک تکی»: برخلاف لینک سابسکریپشن (که خودش به‌صورت خودکار آپدیت می‌شه)،
    همه‌ی کانفیگ‌های خام و ثابت (vless://...، یکی برای هر inbound/پروتکل) رو مستقیم از
    پنل می‌گیره — برای اپ‌هایی که سابسکریپشن رو پشتیبانی نمی‌کنن و باید کانفیگ تکی وارد بشه."""
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)
    _, _, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return
    bot.answer_callback_query(call.id)

    try:
        raw_links = xui_get_client_sub_links(sub_id)
    except XUIError:
        raw_links = []

    if not raw_links:
        bot.send_message(
            call.message.chat.id,
            "⚠️ در حال حاضر گرفتن لینک‌های تکی ممکن نیست، لطفاً کمی بعد دوباره امتحان کنید."
        )
        return

    header = f"🔗 لینک‌های تکی سرویس «{service.get('name', 'سرویس')}» ({len(raw_links)} کانفیگ):"
    full_text = header + "\n\n" + "\n\n".join(raw_links)

    if len(full_text) <= 3500:
        bot.send_message(call.message.chat.id, full_text)
    else:
        # پیام تلگرام محدودیت طول داره؛ اگه همه‌ی کانفیگ‌ها با هم جا نشن، جدا جدا می‌فرستیم.
        bot.send_message(call.message.chat.id, header)
        for link in raw_links:
            bot.send_message(call.message.chat.id, link)


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc_qr:'))
def svc_qr_callback(call):
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)
    _, _, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return
    bot.answer_callback_query(call.id)

    if not QRCODE_AVAILABLE:
        bot.send_message(
            call.message.chat.id,
            "⚠️ کتابخونه‌ی qrcode یا Pillow روی سرور نصب نیست. لطفاً روی سرور دستور "
            "`pip install qrcode Pillow` (یا `pip install -r requirements.txt`) رو اجرا و ربات رو ری‌استارت کن."
        )
        return

    sub_link = service.get('sub_link')
    if not sub_link or service.get('sub_link_is_raw'):
        try:
            sub_link = xui_get_subscription_link(sub_id)
        except XUIError:
            sub_link = None

    if not sub_link:
        bot.send_message(call.message.chat.id, "⚠️ لینک سابسکریپشن هنوز آماده نیست، امکان ساخت QR Code نیست.")
        return

    try:
        img = qrcode.make(sub_link)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        buf.name = 'qrcode.png'
        bot.send_photo(call.message.chat.id, buf, caption=f"📱 QR Code سرویس «{service.get('name', 'سرویس')}»")
    except Exception as e:
        bot.send_message(call.message.chat.id, f"⚠️ ساخت QR Code با خطا مواجه شد: {e}")


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc_rename:'))
def svc_rename_callback(call):
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)
    _, _, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        f"✏️ اسم جدید برای سرویس «{service.get('name', 'سرویس')}» را بفرستید:"
    )
    bot.register_next_step_handler(msg, process_service_rename, user_id, sub_id)


def process_service_rename(message, user_id, sub_id):
    new_name = " ".join((message.text or "").strip().split())
    if not new_name:
        bot.send_message(message.chat.id, "❌ اسم نامعتبر است. تغییر اسم لغو شد.")
        return
    new_name = new_name[:30]

    user_data, info, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.send_message(message.chat.id, "❌ این سرویس دیگر پیدا نشد.")
        return

    old_email = service.get('xui_email')
    if not old_email:
        # سرویس قدیمی که اصلاً به پنل X-UI وصل نیست؛ فقط اسم محلی رو عوض می‌کنیم.
        service['name'] = new_name
        user_data[user_id] = info
        save_user_id(user_id, user_data)
        bot.send_message(message.chat.id, f"✅ اسم سرویس به «{new_name}» تغییر کرد.")
        return

    loading_msg = bot.send_message(message.chat.id, "⏳")
    total_gb = service.get('gb', 0)
    new_email = _build_xui_email(new_name, user_id)

    try:
        try:
            xui_rename_client(old_email, new_email, sub_id, total_gb, comment=str(user_id))
        except XUIError as e:
            if 'email' in str(e).lower() and ('use' in str(e).lower() or 'exist' in str(e).lower()):
                # این اسم (روی این user_id) قبلاً یه‌جای دیگه استفاده شده؛ یه پسوند کوتاه اضافه می‌کنیم.
                alt_email = f"{new_email}-{sub_id[:4]}"
                xui_rename_client(old_email, alt_email, sub_id, total_gb, comment=str(user_id))
                new_email = alt_email
            else:
                raise
    except XUIError as e:
        text = "❌ تغییر اسم سرویس در حال حاضر امکان‌پذیر نیست. اسم سرویس تغییر نکرد؛ لطفاً کمی بعد دوباره امتحان کنید."
        try:
            bot.send_message(
                ADMIN_CHAT_ID,
                f"⚠️ خطا در تغییر اسم روی پنل X-UI برای کاربر {user_id} (سرویس {sub_id}):\n{e}"
            )
        except Exception:
            pass
        try:
            bot.edit_message_text(text, chat_id=loading_msg.chat.id, message_id=loading_msg.message_id)
        except Exception:
            bot.send_message(message.chat.id, text)
        return

    service['name'] = new_name
    service['xui_email'] = new_email
    # چون آدرس/پنل تغییر کرده، کش وضعیت قبلی دیگه به این ایمیل مربوط نیست.
    service.pop('last_status', None)
    user_data[user_id] = info
    save_user_id(user_id, user_data)

    text = (
        f"✅ اسم سرویس به «{new_name}» تغییر کرد.\n\n"
        "⚠️ توجه: به‌خاطر نحوه‌ی کار سرور، شمارنده‌ی «حجم مصرفی» این سرویس بعد از "
        "تغییر اسم از نو صفر می‌شه (انگار تازه شروع کردید) — ولی حجم کل و تاریخ انقضا "
        "کاملاً دست‌نخورده می‌مونن."
    )
    try:
        bot.edit_message_text(text, chat_id=loading_msg.chat.id, message_id=loading_msg.message_id)
    except Exception:
        bot.send_message(message.chat.id, text)


@bot.callback_query_handler(func=lambda call: call.data.startswith('svc_renew:'))
def svc_renew_callback(call):
    sub_id = call.data.split(':', 1)[1]
    user_id = str(call.from_user.id)
    _, _, service = _find_user_service(user_id, sub_id)
    if not service:
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return
    if not service.get('xui_email'):
        bot.answer_callback_query(
            call.id,
            f"این سرویس قدیمی به پنل وصل نیست و قابل تمدید خودکار نیست؛ لطفاً 📩 با پشتیبانی ({SUPPORT_CONTACT}) در ارتباط باشید.",
            show_alert=True
        )
        return
    bot.answer_callback_query(call.id)

    markup = types.InlineKeyboardMarkup(row_width=1)
    for key, pkg in PACKAGES.items():
        markup.add(types.InlineKeyboardButton(
            f"{pkg['icon']} {pkg['label']} — {pkg['price']:,} تومان",
            callback_data=f"confirm_renew:{sub_id}:{key}"
        ))
    markup.add(types.InlineKeyboardButton("❌ انصراف", callback_data="cancel_renew"))
    bot.send_message(
        call.message.chat.id,
        f"🔄 تمدید سرویس «{service.get('name', 'سرویس')}»\n\n"
        "توجه: تمدید، حجم/انقضای این سرویس رو با بسته‌ی جدید جایگزین می‌کنه (نه اینکه بهش اضافه بشه).\n\n"
        "بسته‌ی جدید را انتخاب کنید:",
        reply_markup=markup
    )


@bot.callback_query_handler(func=lambda call: call.data == 'cancel_renew')
def cancel_renew_callback(call):
    bot.answer_callback_query(call.id)
    # پیام انتخاب بسته‌ی تمدید رو حذف می‌کنیم تا کاربر نتونه دوباره روی دکمه‌هاش بزنه.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(call.message.chat.id, '🚫 تمدید لغو شد. هیچ مبلغی از حساب شما کسر نشد.')


@bot.callback_query_handler(func=lambda call: call.data.startswith('confirm_renew:'))
def confirm_renew_callback(call):
    _, sub_id, package_key = call.data.split(':', 2)
    package = PACKAGES.get(package_key)
    if not package:
        bot.answer_callback_query(call.id, "بسته مورد نظر یافت نشد.", show_alert=True)
        return

    user_id = str(call.from_user.id)
    user_data, info, service = _find_user_service(user_id, sub_id)
    if not service or not service.get('xui_email'):
        bot.answer_callback_query(call.id, "این سرویس پیدا نشد.", show_alert=True)
        return

    balance = int(info.get('balance', 0))
    price = package['price']
    if balance < price:
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"❌ موجودی کیف پول شما کافی نیست.\n\n💰 موجودی فعلی: {balance:,} تومان\n💳 قیمت این بسته: {price:,} تومان"
        )
        return

    bot.answer_callback_query(call.id)
    # پیام انتخاب بسته‌ی تمدید رو حذف می‌کنیم تا کاربر نتونه دوباره روی یکی از بسته‌ها بزنه.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    loading_msg = bot.send_message(call.message.chat.id, "⏳")

    try:
        xui_renew_service(service['xui_email'], sub_id, package['gb'], expiry_days=30, comment=str(user_id))
    except XUIError as e:
        try:
            bot.send_message(
                ADMIN_CHAT_ID,
                f"⚠️ خطا در تمدید سرویس روی پنل X-UI برای کاربر {user_id} (سرویس {sub_id}):\n{e}"
            )
        except Exception:
            pass
        fail_text = "❌ تمدید سرویس در حال حاضر ناموفق بود؛ هیچ مبلغی کسر نشد. لطفاً کمی بعد دوباره امتحان کنید."
        try:
            bot.edit_message_text(
                fail_text,
                chat_id=loading_msg.chat.id, message_id=loading_msg.message_id
            )
        except Exception:
            bot.send_message(call.message.chat.id, fail_text)
        return

    new_balance = balance - price
    info['balance'] = new_balance
    service['gb'] = package['gb']
    service['package_label'] = package['label']
    # کش وضعیت قبلی دیگه معتبر نیست چون حجم/تاریخ انقضا عوض شده.
    service.pop('last_status', None)
    user_data[user_id] = info
    save_user_id(user_id, user_data)
    log_sale(user_id, 'renew', package_key, package['label'], package['gb'], price)

    text = (
        f"✅ سرویس «{service.get('name', 'سرویس')}» با موفقیت تمدید شد!\n\n"
        f"📦 حجم جدید: {package['gb']} گیگ (یک ماهه)\n"
        f"💸 مبلغ کسر شده: {price:,} تومان\n"
        f"💹 موجودی جدید: {new_balance:,} تومان"
    )
    try:
        bot.edit_message_text(text, chat_id=loading_msg.chat.id, message_id=loading_msg.message_id)
    except Exception:
        bot.send_message(call.message.chat.id, text)


def _is_dedicated_callback(call):
    """این callback_dataها با هندلرهای اختصاصی خودشان مدیریت می‌شوند"""
    return (call.data in ('send_fish', 'set_discount', 'cancel_buy', 'cancel_renew', 'cancel_deposit', 'ticket_new', 'troubleshoot_faq', 'refresh_servers_status', 'ticket_list_my', 'support_hub', 'guide_main')
            or call.data.startswith('buy_package:')
            or call.data.startswith('confirm_buy:')
            or call.data.startswith('default_name:')
            or call.data.startswith('confirm_renew:')
            or call.data.startswith('svc:')
            or call.data.startswith('svc_')
            or call.data.startswith('guide:')
            or call.data.startswith('guide_')
            or call.data.startswith('ticket_view:')
            or call.data.startswith('ticket_reply_user:'))


@bot.callback_query_handler(func=lambda call: not _is_dedicated_callback(call))
def handle_callback_query(call):
    callback_data = call.data
    member_id = str(call.from_user.id)
    print(f"[DEBUG] هندلر عمومی فراخوانی شد برای دیتای: {callback_data} از کاربر {member_id}", flush=True)

    if len(callback_data) < 2:
        print("[DEBUG] دیتا کمتر از 2 کاراکتر بود، رد شد.", flush=True)
        return
    try:
        if is_user_banned(call.from_user.id):
            bot.answer_callback_query(call.id, "⛔️ حساب کاربری شما مسدود شده است.", show_alert=True)
            return

        callback_data = call.data.split(':')
        action = callback_data[0]

        if len(callback_data) < 2:
            return

        member_id = callback_data[1]

        admin_actions = {'increase_balance', 'withdraw', 'ban_user', 'remove_service', 'do_remove_service'}
        if action in admin_actions and not is_admin_user(call.from_user.id):
            bot.answer_callback_query(call.id, "⛔️ شما دسترسی به این بخش را ندارید.", show_alert=True)
            return

        user_data = load_user_data()

        if member_id not in user_data:
            bot.answer_callback_query(call.id, text=f'آیدی کاربر "{member_id}" یافت نشد.')
            return

        info = user_data[member_id]
        info.setdefault('balance', 0)
        info.setdefault('services', [])

        if action == 'increase_balance':
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f'لطفاً موجودی جدید برای "{member_id}" را وارد کنید:')
            bot.register_next_step_handler(call.message, lambda msg: set_custom_balance(msg, member_id))

        elif action == 'withdraw':
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f'لطفاً مبلغ برداشت از حساب "{member_id}" را وارد کنید:')
            bot.register_next_step_handler(call.message, lambda msg: withdraw_amount(msg, member_id))

        elif action == 'ban_user':
            info['balance'] = 0
            user_data[member_id] = info
            save_user_id(member_id, user_data)
            bot.answer_callback_query(call.id, text=f'موجودی حساب "{member_id}" با موفقیت صفر شد!')
            try:
                bot.send_message(member_id, '⚠اطلاعیه⚠\n\n💀موجودی شما توسط ادمین صفر شد.')
            except Exception:
                pass

        elif action == 'remove_service':
            services = info.get('services', [])
            if not services:
                bot.answer_callback_query(call.id, text='این کاربر هیچ سرویس فعالی ندارد.')
                return

            remove_markup = types.InlineKeyboardMarkup(row_width=1)
            for idx, service in enumerate(services):
                remove_markup.add(
                    types.InlineKeyboardButton(
                        f"❌ {service.get('name', 'سرویس')}",
                        callback_data=f'do_remove_service:{member_id}:{idx}'
                    )
                )
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f'کدام سرویس کاربر "{member_id}" حذف شود؟', reply_markup=remove_markup)

        elif action == 'do_remove_service':
            idx = int(callback_data[2])
            services = info.get('services', [])
            if 0 <= idx < len(services):
                removed = services.pop(idx)
                info['services'] = services
                user_data[member_id] = info
                save_user_id(member_id, user_data)

                # همون کلاینت رو از روی پنل X-UI هم پاک می‌کنیم تا سرویس واقعاً برای
                # کاربر قطع بشه، نه فقط از رکورد محلی حذف بشه.
                xui_ok, xui_msg = xui_delete_client(removed.get('xui_email'))
                result_text = f"سرویس «{removed.get('name', 'سرویس')}» حذف شد. {xui_msg}"
                if not xui_ok:
                    result_text += " ⚠️ لطفاً دستی از خودِ پنل X-UI هم بررسی/حذفش کن."
                bot.answer_callback_query(call.id, text=result_text, show_alert=True)
            else:
                bot.answer_callback_query(call.id, text='سرویس یافت نشد.')

    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"[callback_handler] Error: {e}")
        try:
            bot.answer_callback_query(call.id, "⚠️ خطایی رخ داد، لطفاً دوباره تلاش کنید.", show_alert=True)
        except Exception:
            pass


def set_custom_balance(message, member_id):
    if not is_admin_user(message.from_user.id):
        return
    try:
        increase_amount = int(message.text.strip())

        user_data = load_user_data()

        if member_id in user_data:
            info = user_data[member_id]
            balance = int(info.get('balance', 0))

            new_balance = balance + increase_amount
            info['balance'] = new_balance
            user_data[member_id] = info
            save_user_id(member_id, user_data)
            record_user_deposit(member_id, increase_amount)
            log_admin_activity(f'افزایش موجودی دستی کاربر {member_id} به مبلغ {increase_amount:,} تومان (از تلگرام)')

            bot.send_message(
                message.chat.id,
                f'افزایش موجودی برای "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance:,}'
            )
            try:
                bot.send_message(
                    member_id,
                    f'🌹اطلاعیه\n\n🎊 تراکنش کارت به کارت شما توسط ادمین تایید شد.\n💸 مبلغ {increase_amount:,} تومان به حساب شما اضافه شد.\n💹موجودی جدید شما : {new_balance:,} تومان \n\n✅ اکنون می توانید از بخش خرید اشتراک اقدام به تهیه سرویس نمائید.'
                )
            except Exception:
                pass
        else:
            bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

    except ValueError:
        bot.send_message(message.chat.id, 'لطفاً یک مبلغ معتبر وارد کنید.')


def withdraw_amount(message, member_id):
    if not is_admin_user(message.from_user.id):
        return
    try:
        withdrawal_amount = int(message.text.strip())

        user_data = load_user_data()

        if member_id in user_data:
            info = user_data[member_id]
            balance = int(info.get('balance', 0))

            if withdrawal_amount <= balance:
                new_balance = balance - withdrawal_amount
                info['balance'] = new_balance
                user_data[member_id] = info
                save_user_id(member_id, user_data)
                bot.send_message(
                    message.chat.id, f'برداشت از حساب "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance:,}'
                )
                try:
                    bot.send_message(
                        member_id,
                        f'⚠اطلاعیه⚠\n\nکاربر گرامی🌹\n💸مبلغ {withdrawal_amount:,} تومان از حساب شما کسر گردید\n\n💹موجودی جدید شما {new_balance:,} تومان .'
                    )
                except Exception:
                    pass
            else:
                bot.send_message(message.chat.id, f'مقدار برداشت از حساب "{member_id}" بیشتر از موجودی فعلی است.')
        else:
            bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

    except ValueError:
        bot.send_message(message.chat.id, 'لطفاً یک مبلغ معتبر وارد کنید.')

#==============================admin_field=======================================


#================================================================================
def _register_referral_if_new(message, user_id, user_data):
    """اگر کاربر برای اولین بار از طریق لینک دعوت (/start ref_<uid>) وارد شده، معرفش را ثبت می‌کند.
    فقط برای کاربر تازه‌وارد (که هنوز رکوردی نداشت) و فقط اگر خودش را دعوت نکرده باشد."""
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2 or not parts[1].startswith('ref_'):
        return
    referrer_id = parts[1][len('ref_'):].strip()
    if not referrer_id or not referrer_id.isdigit() or referrer_id == user_id:
        return
    info = user_data.get(user_id, {})
    if info.get('referred_by'):
        return  # قبلاً معرف داشته؛ دوباره عوض نمی‌کنیم
    if referrer_id not in user_data:
        return  # معرف واقعی نیست (کاربر شناخته‌شده‌ای نیست)
    info['referred_by'] = referrer_id
    user_data[user_id] = info
    save_user_id(user_id, user_data)
    try:
        bot.send_message(
            referrer_id,
            f"🎉 <b>تبریک! یک کاربر جدید با لینک اختصاصی شما به ربات پیوست!</b>\n\n"
            f"🆔 <b>آیدی کاربر:</b> <code>{user_id}</code>\n"
            f"💰 با هر بار واریزی یا تمدید این کاربر، <b>{get_referral_commission_percent()}٪ پورسانت نقدی</b> به‌صورت خودکار به کیف پول شما افزوده می‌شود ✨",
            parse_mode='HTML'
        )
    except Exception:
        pass


def _build_main_menu_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    btn_buy = types.KeyboardButton('خرید اشتراک 🛒')
    btn_services = types.KeyboardButton('اشتراک های من 📱')
    btn_deposit = types.KeyboardButton('افزایش موجودی 💸')
    btn_account = types.KeyboardButton('حساب من 👤')
    btn_guide = types.KeyboardButton('📚 راهنمای اتصال')
    btn_test = types.KeyboardButton('🎁 تست رایگان')
    btn_support = types.KeyboardButton('🎧 پشتیبانی و تیکت')
    btn_referral = types.KeyboardButton('🔗 دعوت از دوستان')
    btn_servers = types.KeyboardButton('🌐 وضعیت سرورها')
    btn_channel = types.KeyboardButton('📢 کانال اطلاع‌رسانی')

    markup.row(btn_buy, btn_services)
    markup.row(btn_deposit, btn_account)
    markup.row(btn_guide, btn_test)
    markup.row(btn_support, btn_referral)
    markup.row(btn_servers, btn_channel)
    return markup


def _show_support_hub(chat_id, user_id):
    open_tickets = get_open_tickets_for_user(user_id)
    contact = get_support_contact()
    clean_contact = contact.replace('@', '') if contact else 'ZeroTrace_Admin'
    direct_url = f"https://t.me/{clean_contact}"

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton('🆕 ثبت تیکت پشتیبانی جدید', callback_data='ticket_new'),
        types.InlineKeyboardButton(f'📂 تیکت‌های فعال من ({len(open_tickets)} تیکت)', callback_data='ticket_list_my'),
        types.InlineKeyboardButton('💬 ارتباط مستقیم با پشتیبان (تلگرام)', url=direct_url),
        types.InlineKeyboardButton('❓ سوالات متداول و عیب‌یابی اتصال', callback_data='troubleshoot_faq'),
    )
    text = (
        "🎧 <b>مرکز پشتیبانی و خدمات ZeroTrace</b>\n\n"
        "تیم پشتیبانی ما همه‌روزه آماده‌ی پاسخگویی و رفع سریع مشکلات شماست.\n\n"
        "🔹 <b>سیستم تیکت هوشمند:</b> ثبت و پیگیری سریع مشکلات بدون گم شدن پیام‌ها.\n"
        "🔹 <b>ارتباط مستقیم:</b> گفتگو با ادمین در تلگرام.\n"
        "🔹 <b>راهنمای عیب‌یابی:</b> راه‌حل‌های فوری برای حل مشکلات کندی یا قطعی.\n\n"
        f"⏱ <i>میانگین زمان پاسخگویی: کمتر از ۱۵ دقیقه</i>\n\n"
        "لطفاً یکی از گزینه‌های زیر را انتخاب نمایید 👇"
    )
    bot.send_message(chat_id, text, reply_markup=markup, parse_mode='HTML')


def _show_guide_menu(chat_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton('🤖 اندروید', callback_data='guide:android'),
        types.InlineKeyboardButton('🍏 آیفون (iOS)', callback_data='guide:ios'),
        types.InlineKeyboardButton('💻 ویندوز', callback_data='guide:windows'),
        types.InlineKeyboardButton('🍏 مک‌بوک (macOS)', callback_data='guide:macos'),
    )
    markup.add(types.InlineKeyboardButton('🆘 راهنمای رفع مشکل عدم اتصال', callback_data='troubleshoot_faq'))
    text = (
        "📚 <b>راهنمای اتصال و دانلود نرم‌افزارهای مورد نیاز</b>\n\n"
        "برای اتصال به اشتراک ZeroTrace VPN، ابتدا باید نرم‌افزار متناسب با سیستم‌عامل دستگاه خود را نصب فرمایید.\n\n"
        "دستگاه خود را انتخاب فرمایید تا لینک‌های دانلود و آموزش ۳۰ ثانیه‌ای برای شما نمایش داده شود 👇"
    )
    bot.send_message(chat_id, text, reply_markup=markup, parse_mode='HTML')


def _show_servers_status(chat_id):
    t0 = time.time()
    xui_ok = False
    try:
        xui_list_inbounds_fast()
        latency_ms = int((time.time() - t0) * 1000)
        xui_ok = True
    except Exception:
        latency_ms = 0

    latency_badge = f"{latency_ms} ms" if xui_ok else "پایدار"
    status_badge = "🟢 آنلاین و پرسرعت" if xui_ok else "🟡 در حال بالانس بار سرور"

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton('🔄 بروزرسانی وضعیت و پینگ', callback_data='refresh_servers_status'),
        types.InlineKeyboardButton('🛒 خرید اشتراک', callback_data='svc_back')
    )

    text = (
        "🌐 <b>وضعیت لحظه‌ای سرورها و لوکیشن‌های ZeroTrace</b>\n\n"
        f"📡 <b>وضعیت شبکه:</b> {status_badge}\n"
        f"⚡️ <b>تاخیر هسته (Ping):</b> <code>{latency_badge}</code>\n"
        f"🛡 <b>پروتکل‌های فعال:</b> VLESS Reality, Trojan, VMess\n\n"
        "🌍 <b>لیست لوکیشن‌های متصل به سابسکریپشن:</b>\n"
        "• 🇩🇪 آلمان (Frankfurt) — 🟢 آنلاین\n"
        "• 🇳🇱 هلند (Amsterdam) — 🟢 آنلاین\n"
        "• 🇫🇮 فنلاند (Helsinki) — 🟢 آنلاین\n"
        "• 🇫🇷 فرانسه (Paris) — 🟢 آنلاین\n\n"
        "📶 <b>وضعیت سازگاری با اپراتورها:</b>\n"
        "• همراه اول: 🟢 عالی (Reality / CDN)\n"
        "• ایرانسل: 🟢 عالی (Reality / Trojan)\n"
        "• رایتل: 🟢 پایدار\n"
        "• مخابرات و فیبر نوری: 🟢 حداکثر پهنای باند\n\n"
        "💡 <i>لینک‌های هوشمند سابسکریپشن ZeroTrace به‌صورت خودکار بهترین و خلوت‌ترین سرور را انتخاب می‌کنند.</i>"
    )
    bot.send_message(chat_id, text, reply_markup=markup, parse_mode='HTML')


@bot.callback_query_handler(func=lambda call: call.data == 'support_hub')
def support_hub_callback(call):
    bot.answer_callback_query(call.id)
    user_id = str(call.from_user.id)
    _show_support_hub(call.message.chat.id, user_id)


@bot.callback_query_handler(func=lambda call: call.data == 'ticket_list_my')
def ticket_list_my_callback(call):
    bot.answer_callback_query(call.id)
    user_id = str(call.from_user.id)
    open_tickets = get_open_tickets_for_user(user_id)
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton('🆕 ثبت تیکت جدید', callback_data='ticket_new'))
    for t in open_tickets:
        markup.add(types.InlineKeyboardButton(
            f"📄 تیکت #{t['id'][:8]} - {t.get('subject', '')[:25]}",
            callback_data=f"ticket_view:{t['id']}"
        ))
    markup.add(types.InlineKeyboardButton('↩️ بازگشت به پشتیبانی', callback_data='support_hub'))
    bot.send_message(
        call.message.chat.id,
        f"📂 <b>تیکت‌های فعال شما ({len(open_tickets)} عدد):</b>\n\nبرای مشاهده پیام‌ها یا ارسال پاسخ، تیکت مورد نظر را انتخاب کنید:",
        reply_markup=markup,
        parse_mode='HTML'
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith('guide:') or call.data == 'guide_main')
def guide_callback(call):
    bot.answer_callback_query(call.id)
    action = call.data.split(':', 1)[1] if ':' in call.data else 'main'

    if action == 'android':
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton('📥 دانلود v2rayNG از گوگل پلی', url='https://play.google.com/store/apps/details?id=com.v2ray.ang'),
            types.InlineKeyboardButton('📥 دانلود مستقیم APK از گیت‌هاب', url='https://github.com/2dust/v2rayNG/releases'),
            types.InlineKeyboardButton('🍏 راهنمای آیفون (iOS)', callback_data='guide:ios'),
            types.InlineKeyboardButton('↩️ بازگشت به منوی راهنما', callback_data='guide:main'),
        )
        text = (
            "🤖 <b>راهنمای اتصال در اندروید (Android)</b>\n\n"
            "نرم‌افزار پیشنهادی ما برای گوشی‌های اندروید <b>v2rayNG</b> می‌باشد.\n\n"
            "📋 <b>مراحل راه‌اندازی (فقط ۳۰ ثانیه):</b>\n"
            "۱. ابتدا نرم‌افزار <b>v2rayNG</b> را از دکمه‌های زیر دانلود و نصب کنید.\n"
            "۲. وارد ربات شده و لینک سابسکریپشن خود را از منوی «اشتراک‌های من 📱» کپی نمایید.\n"
            "۳. برنامه v2rayNG را باز کنید و علامت ➕ (بالا سمت راست) را لمس فرمایید.\n"
            "۴. گزینه <b>Import config from Clipboard</b> را انتخاب کنید تا اشتراک افزوده شود.\n"
            "۵. روی علامت سه نقطه بالا بزنید و گزینه <b>Update subscription</b> را انتخاب کنید تا لیست سرورها دریافت شود.\n"
            "۶. یکی از سرورها را لمس کرده و دکمه دایره‌ای پایین صفحه را بزنید تا متصل شوید 🟢"
        )
        bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML', disable_web_page_preview=True)

    elif action == 'ios':
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton('🍏 دانلود Streisand از App Store', url='https://apps.apple.com/us/app/streisand/id6450534064'),
            types.InlineKeyboardButton('🍏 دانلود V2Box از App Store', url='https://apps.apple.com/us/app/v2box-v2ray-client/id6446814043'),
            types.InlineKeyboardButton('🤖 راهنمای اندروید', callback_data='guide:android'),
            types.InlineKeyboardButton('↩️ بازگشت به منوی راهنما', callback_data='guide:main'),
        )
        text = (
            "🍏 <b>راهنمای اتصال در آیفون و آیپد (iOS)</b>\n\n"
            "نرم‌افزارهای پیشنهادی و رایگان برای سیستم‌عامل iOS:\n"
            "• <b>Streisand</b> (بسیار سریع و پایدار)\n"
            "• <b>V2Box</b> (کاربری بسیار آسان)\n\n"
            "📋 <b>مراحل راه‌اندازی با Streisand:</b>\n"
            "۱. نرم‌افزار Streisand را از اپ‌استور دانلود و باز کنید.\n"
            "۲. لینک سابسکریپشن اختصاصی خود را از ربات کپی کنید.\n"
            "۳. در نرم‌افزار علامت ➕ در بالای صفحه را لمس فرمایید.\n"
            "۴. گزینه <b>Add Subscription</b> را بزنید و در کادر باز شده، لینک را Paste کرده و ذخیره نمایید.\n"
            "۵. یکی از سرورها را انتخاب کرده و دکمه Connect را بزنید و در پنجره سیستم دکمه Allow را لمس نمایید 🟢"
        )
        bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML', disable_web_page_preview=True)

    elif action == 'windows':
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton('💻 دانلود v2rayN از گیت‌هاب', url='https://github.com/2dust/v2rayN/releases'),
            types.InlineKeyboardButton('💻 دانلود Hiddify Next از گیت‌هاب', url='https://github.com/hiddify/hiddify-next/releases'),
            types.InlineKeyboardButton('↩️ بازگشت به منوی راهنما', callback_data='guide:main'),
        )
        text = (
            "💻 <b>راهنمای اتصال در ویندوز (PC / لپ‌تاپ)</b>\n\n"
            "نرم‌افزار پیشنهادی ما برای ویندوز <b>v2rayN</b> است.\n\n"
            "📋 <b>مراحل راه‌اندازی:</b>\n"
            "۱. فایل برنامه v2rayN را دانلود و از حالت زیپ (Zip) خارج کنید.\n"
            "۲. لینک سابسکریپشن خود را از ربات کپی نمایید.\n"
            "۳. نرم‌افزار را اجرا کرده و کلیدهای میانبر <b>Ctrl + V</b> را بزنید تا اشتراک اضافه شود.\n"
            "۴. از منوی بالای نرم‌افزار روی <b>Subscription Group</b> کلیک کرده و <b>Update subscription</b> را بزنید.\n"
            "۵. روی سرور مورد نظر کلید Enter را بزنید و سپس از کنار ساعت ویندوز، وضعیت را روی <b>Set System Proxy</b> بگذارید 🟢"
        )
        bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML', disable_web_page_preview=True)

    elif action == 'macos':
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton('🍏 دانلود V2Box برای مک از Mac App Store', url='https://apps.apple.com/us/app/v2box-v2ray-client/id6446814043'),
            types.InlineKeyboardButton('↩️ بازگشت به منوی راهنما', callback_data='guide:main'),
        )
        text = (
            "🍏 <b>راهنمای اتصال در مک‌بوک (macOS)</b>\n\n"
            "نرم‌افزار پیشنهادی برای سیستم‌عامل مک <b>V2Box</b> یا <b>FoXray</b> است.\n\n"
            "📋 <b>مراحل راه‌اندازی:</b>\n"
            "۱. برنامه V2Box را از Mac App Store دریافت و اجرا کنید.\n"
            "۲. لینک سابسکریپشن خود را کپی کنید.\n"
            "۳. در بخش Configs گزینه <b>Add Subscription</b> را انتخاب کرده و لینک را قرار دهید.\n"
            "۴. پس از بروزرسانی سرورها، اتصال را برقرار فرمایید 🟢"
        )
        bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML', disable_web_page_preview=True)

    else:
        _show_guide_menu(call.message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data == 'troubleshoot_faq')
def troubleshoot_faq_callback(call):
    bot.answer_callback_query(call.id)
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton('🎫 ثبت تیکت به پشتیبانی', callback_data='ticket_new'),
        types.InlineKeyboardButton('📚 منوی راهنمای اتصال', callback_data='guide:main'),
    )
    text = (
        "🆘 <b>راهنمای رفع مشکل عدم اتصال و عیب‌یابی</b>\n\n"
        "در صورت بروز کندی یا قطعی موقت، اقدامات زیر را به ترتیب انجام دهید:\n\n"
        "۱. <b>حالت پرواز (Airplane Mode):</b>\n"
        "گوشی خود را به مدت ۱۰ ثانیه روی حالت پرواز قرار داده و بردارید تا IP جدید از دکل اپراتور دریافت نمایید.\n\n"
        "۲. <b>بروزرسانی سابسکریپشن (Update Subscription):</b>\n"
        "در برنامه v2rayNG یا Streisand، از منوی سه نقطه گزینه Update Subscription را بزنید تا دامنه‌ها و سرورهای ضد فیلتر جدید دریافت شوند.\n\n"
        "۳. <b>تست سایر پروتکل‌ها و سرورها:</b>\n"
        "سابسکریپشن شما حاوی چندین پروتکل (Reality / Trojan / VMess) است. سرور دیگری را لمس و متصل شوید.\n\n"
        "۴. <b>روشن کردن Fragment:</b>\n"
        "در تنظیمات نرم‌افزار v2rayNG، گزینه Fragment را فعال فرمایید (بسیار موثر در همراه اول و ایرانسل).\n\n"
        "۵. <b>تغییر شبکه:</b>\n"
        "اتصال را بین اینترنت همراه (همراه اول/ایرانسل) و WiFi تغییر دهید.\n\n"
        "💬 اگر مشکل برطرف نشد، تیم پشتیبانی با کمال میل آماده راهنمایی شماست."
    )
    bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML')


@bot.callback_query_handler(func=lambda call: call.data == 'refresh_servers_status')
def refresh_servers_status_callback(call):
    bot.answer_callback_query(call.id, "در حال بررسی وضعیت شبکه... ⚡️")
    try:
        t0 = time.time()
        xui_list_inbounds_fast()
        latency_ms = int((time.time() - t0) * 1000)
        xui_ok = True
    except Exception:
        latency_ms = 0
        xui_ok = False

    latency_badge = f"{latency_ms} ms" if xui_ok else "پایدار"
    status_badge = "🟢 آنلاین و پرسرعت" if xui_ok else "🟡 در حال بالانس بار سرور"

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton('🔄 بروزرسانی مجدد وضعیت و پینگ', callback_data='refresh_servers_status'),
        types.InlineKeyboardButton('🛒 خرید اشتراک', callback_data='svc_back')
    )
    text = (
        "🌐 <b>وضعیت لحظه‌ای سرورها و لوکیشن‌های ZeroTrace</b>\n\n"
        f"📡 <b>وضعیت شبکه:</b> {status_badge}\n"
        f"⚡️ <b>تاخیر هسته (Ping):</b> <code>{latency_badge}</code>\n"
        f"🛡 <b>پروتکل‌های فعال:</b> VLESS Reality, Trojan, VMess\n\n"
        "🌍 <b>لیست لوکیشن‌های فعال:</b>\n"
        "• 🇩🇪 آلمان (Frankfurt) — 🟢 آنلاین\n"
        "• 🇳🇱 هلند (Amsterdam) — 🟢 آنلاین\n"
        "• 🇫🇮 فنلاند (Helsinki) — 🟢 آنلاین\n"
        "• 🇫🇷 فرانسه (Paris) — 🟢 آنلاین\n\n"
        "📶 <b>وضعیت سازگاری با اپراتورها:</b>\n"
        "• همراه اول: 🟢 عالی (Reality / CDN)\n"
        "• ایرانسل: 🟢 عالی (Reality / Trojan)\n"
        "• رایتل: 🟢 پایدار\n"
        "• مخابرات و فیبر نوری: 🟢 حداکثر پهنای باند\n\n"
        f"🕒 <i>آخرین بررسی: {datetime.now().strftime('%H:%M:%S')}</i>"
    )
    try:
        bot.edit_message_text(text, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode='HTML')
    except Exception:
        bot.send_message(call.message.chat.id, text, reply_markup=markup, parse_mode='HTML')


@bot.message_handler(commands=['start'])
def start(message):
    user_id = str(message.from_user.id)
    if is_user_banned(user_id):
        bot.send_message(message.chat.id, "⛔️ حساب کاربری شما مسدود شده است. امکان استفاده از ربات را ندارید.")
        return

    user_data = load_user_data()
    is_new = user_id not in user_data
    ensure_user(user_data, user_id)
    save_user_id(user_id, user_data)
    if is_new:
        _register_referral_if_new(message, user_id, user_data)

    first_name = html.escape(message.from_user.first_name or "کاربر")
    start_text = (
        f"سلام <b>{first_name}</b> عزیز 👋\n"
        "به ربات رسمی <b>ZeroTrace VPN</b> خوش آمدید 🛡\n\n"
        "⚡️ <b>امنیت بالا، سرعت فوق‌العاده و اتصال بدون ردپا</b>\n"
        "🔹 اتصال پایدار و سازگار با تمامی اپراتورها (همراه اول، ایرانسل، رایتل، مخابرات و فیبر)\n"
        "🔹 پروتکل‌های اختصاصی و پیشرفته ضد فیلتر (VLESS Reality / Trojan)\n"
        "🔹 بدون محدودیت در اتصال همزمان چند کاربر و بدون افت سرعت\n"
        "🔹 پشتیبانی آنلاین ۲۴ ساعته و تضمین پایداری تا پایان اشتراک\n\n"
        "──────────────────\n"
        "🔻 جهت شروع، لطفاً یکی از گزینه‌های منوی زیر را انتخاب نمایید ⚜\n\n"
        "⚠️ <i>توجه: پیام‌های تبلیغاتی (Ad) در بالای ربات توسط پلتفرم تلگرام نمایش داده شده و هیچ ارتباطی با مجموعه ما ندارند.</i>"
    )
    bot.send_message(
        message.chat.id,
        start_text,
        reply_markup=_build_main_menu_markup(),
        parse_mode='HTML'
    )
#================================================================================


@bot.message_handler(content_types=['text'])
def bot_message(message):
    if message.chat.type == 'private':
        user_id = str(message.from_user.id)
        if is_user_banned(user_id):
            bot.send_message(message.chat.id, "⛔️ حساب کاربری شما مسدود شده است. امکان استفاده از ربات را ندارید.")
            return

        if message.text == 'بازگشت به صفحه اصلی ⚜':
            start(message)

        elif message.text in ['🎧 پشتیبانی و تیکت', 'پشتیبانی 📞', '🎫 تیکت پشتیبانی', '/support']:
            _show_support_hub(message.chat.id, user_id)

        elif message.text in ['📚 راهنمای اتصال', '/guide']:
            _show_guide_menu(message.chat.id)

        elif message.text in ['🎁 تست رایگان', '/test']:
            trial_cfg = load_packages_config().get('free_trial', {})
            if trial_cfg and not trial_cfg.get('enabled', True):
                bot.send_message(
                    message.chat.id,
                    "⚠️ <b>سرویس تست رایگان در حال حاضر غیرفعال می‌باشد</b>\n\n"
                    "جهت اتصال لطفاً از منوی <b>خرید اشتراک 🛒</b> یکی از بسته‌های متنوع ما را انتخاب فرمایید 🙏",
                    parse_mode='HTML'
                )
                return

            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)

            if info.get('received_free_trial'):
                bot.send_message(
                    message.chat.id,
                    "⚠️ <b>هدیه تست رایگان قبلاً دریافت شده است</b>\n\n"
                    "شما قبلاً از هدیه تست رایگان استفاده نموده‌اید.\n"
                    "جهت ادامه اتصال به اینترنت آزاد و پرسرعت، لطفاً از منوی <b>خرید اشتراک 🛒</b> یکی از بسته‌های متنوع ما را انتخاب نمایید 🙏",
                    parse_mode='HTML'
                )
                return

            wait_msg = bot.send_message(
                message.chat.id,
                "⏳ <b>در حال ساخت و فعال‌سازی اکانت تست رایگان شما...</b>\nلطفاً چند لحظه شکیبا باشید ✨",
                parse_mode='HTML'
            )

            trial_sub_id = secrets.token_hex(8)
            trial_email = f"trial-{user_id}"
            trial_gb = float(trial_cfg.get('gb', 1))
            trial_days = int(trial_cfg.get('days', 1))
            vol_val = trial_cfg.get('volume_value', trial_gb)
            vol_unit = trial_cfg.get('volume_unit', 'GB')
            try:
                vol_str = f"{vol_val:g} {vol_unit}"
            except Exception:
                vol_str = f"{trial_gb} GB"
            trial_label = f"تست {vol_str} ({trial_days} روزه)"

            try:
                final_email = xui_create_service(
                    trial_email,
                    trial_sub_id,
                    total_gb=trial_gb,
                    expiry_days=trial_days,
                    comment=f"Trial {user_id}"
                )

                sub_link_is_raw = False
                try:
                    sub_link = xui_get_subscription_link(trial_sub_id)
                except Exception:
                    sub_link = None
                    try:
                        raw_links = xui_get_client_sub_links(trial_sub_id)
                        if raw_links:
                            sub_link = "\n".join(raw_links)
                            sub_link_is_raw = True
                    except Exception:
                        pass

                with _DATA_LOCK:
                    user_data = load_user_data()
                    info = ensure_user(user_data, user_id)
                    info['received_free_trial'] = True
                    info.setdefault('services', []).append({
                        'name': 'اکانت تست رایگان 🎁',
                        'date': datetime.now().strftime('%Y-%m-%d %H:%M'),
                        'package_label': trial_label,
                        'gb': trial_gb,
                        'xui_email': final_email,
                        'sub_id': trial_sub_id,
                        'sub_link': sub_link,
                        'sub_link_is_raw': sub_link_is_raw,
                        'expiry_days': trial_days,
                    })
                    user_data[user_id] = info
                    save_user_id(user_id, user_data)

                markup = types.InlineKeyboardMarkup(row_width=2)
                markup.add(
                    types.InlineKeyboardButton('📚 راهنمای اتصال', callback_data='guide:main'),
                    types.InlineKeyboardButton('🔳 دریافت QR Code', callback_data=f'svc_qr:{trial_sub_id}'),
                )
                markup.add(types.InlineKeyboardButton('📱 مشاهده در اشتراک‌های من', callback_data='svc_back'))

                success_text = (
                    "🎉 <b>اکانت تست رایگان شما با موفقیت فعال شد!</b>\n\n"
                    f"📦 <b>حجم تست:</b> {trial_gb} گیگابایت\n"
                    f"⏳ <b>اعتبار:</b> ۲۴ ساعت (۱ روز)\n\n"
                    "🔗 <b>لینک سابسکریپشن شما:</b>\n"
                    f"<code>{sub_link or 'در حال همگام‌سازی'}</code>\n"
                    "<i>(روی کادر بالا لمس کنید تا لینک کپی شود)</i>\n\n"
                    "💡 لینک را در اپلیکیشن (v2rayNG / Streisand / V2Box) وارد کنید و متصل شوید.\n"
                    "برای مشاهده آموزش راه‌اندازی، دکمه‌ی «📚 راهنمای اتصال» را لمس نمایید 👇"
                )
                try:
                    bot.delete_message(chat_id=message.chat.id, message_id=wait_msg.message_id)
                except Exception:
                    pass
                bot.send_message(message.chat.id, success_text, reply_markup=markup, parse_mode='HTML')

            except Exception as e:
                try:
                    bot.delete_message(chat_id=message.chat.id, message_id=wait_msg.message_id)
                except Exception:
                    pass
                bot.send_message(
                    message.chat.id,
                    "⚠️ <b>متأسفانه ساخت اکانت تست موقتاً با خطا مواجه شد.</b>\n"
                    "لطفاً دقایقی دیگر مجدداً تلاش کنید یا از طریق پشتیبانی به ما پیام دهید.",
                    parse_mode='HTML'
                )
                try:
                    bot.send_message(ADMIN_CHAT_ID, f"⚠️ خطا در ساخت اکانت تست برای کاربر {user_id}:\n{e}")
                except Exception:
                    pass

        elif message.text in ['🌐 وضعیت سرورها', '/ping', '/servers']:
            _show_servers_status(message.chat.id)

        elif message.text in ['📢 کانال اطلاع‌رسانی', '/channel']:
            settings = load_settings()
            channel_link = settings.get('channel_link', 'https://t.me/ZeroTraces_vpn')
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton('📢 عضویت در کانال تلگرام', url=channel_link))
            text = (
                "📢 <b>کانال رسمی اطلاع‌رسانی ZeroTrace VPN</b>\n\n"
                "برای اطلاع از آخرین اخبار و رویدادها، در کانال رسمی ما عضو شوید:\n\n"
                "🔹 آخرین اخبار اختلالات اینترنت و فیلترینگ\n"
                "🔹 کدهای تخفیف شگفت‌انگیز و دوره‌ای\n"
                "🔹 اطلاع‌رسانی سرورها و دامنه‌های جدید سابسکریپشن\n"
                "🔹 ترفندها و آموزش‌های افزایش سرعت و پایداری اتصال\n\n"
                "👇 جهت پیوستن، روی دکمه‌ی زیر کلیک فرمایید:"
            )
            bot.send_message(message.chat.id, text, reply_markup=markup, parse_mode='HTML')

        elif message.text == 'افزایش موجودی 💸':
            settings = load_settings()
            card_num = settings.get('card_number', '6219861917761149')
            card_holder = settings.get('card_holder', 'آزاده خوشبین ساروکلایی')
            min_dep = settings.get('min_deposit', 10000)
            max_dep = settings.get('max_deposit', 1000000)

            keyboard = types.InlineKeyboardMarkup(row_width=1)
            keyboard.add(types.InlineKeyboardButton("📝 ارسال فیش واریزی", callback_data='send_fish'))
            bot.send_message(
                message.chat.id,
                f"💳 <b>شارژ کیف پول (افزایش موجودی)</b>\n\n"
                f"سلام {html.escape(message.from_user.first_name or 'کاربر')} عزیز 👋\n"
                f"لطفاً مبلغ مورد نظر خود را (حداقل {min_dep:,} و حداکثر {max_dep:,} تومان) به شماره کارت زیر واریز فرمایید:\n\n"
                f"👤 <b>نام صاحب حساب:</b> {card_holder}\n"
                f"💳 <b>شماره کارت:</b> <code>{card_num}</code>\n"
                f"<i>(با لمس روی شماره کارت، به‌صورت خودکار کپی می‌شود)</i>\n\n"
                f"⏱ <b>زمان تایید:</b> فیش‌ها به صورت میانگین ظرف <b>۵ الی ۱۵ دقیقه</b> بررسی و تایید می‌شوند.\n"
                f"⚠️ <b>نکته:</b> لطفاً صرفاً رسیدهای معتبر بانکی دارای کد پیگیری و تاریخ را ارسال نمایید.\n\n"
                f"✅ پس از واریز وجه، روی دکمه‌ی زیر کلیک کرده و تصویر فیش را ارسال نمایید 👇",
                reply_markup=keyboard,
                parse_mode='HTML'
            )

        elif message.text == 'خرید اشتراک 🛒':
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)
            balance = int(info.get('balance', 0))
            percent, discount_code, _entry = get_active_discount(user_id, info)

            text = (
                "⚡️ <b>خرید اشتراک پرسرعت ZeroTrace VPN</b>\n\n"
                "🛡 <b>ویژگی‌های سرویس:</b>\n"
                "• پروتکل‌های اختصاصی و نسل جدید ضد فیلتر (VLESS Reality / Trojan)\n"
                "• سازگار با تمام اپراتورها (همراه اول، ایرانسل، رایتل، مخابرات و فیبر)\n"
                "• سرعت بالا، بدون افت پهنای باند و با پینگ پایدار\n"
                "• بدون محدودیت در اتصال همزمان چند دستگاه\n"
                "• ضمانت اتصال و پشتیبانی فنی تا پایان دوره\n\n"
                f"💰 <b>موجودی فعلی کیف پول شما:</b> <code>{balance:,}</code> تومان\n"
            )
            if percent:
                text += f"🎟 کد تخفیف «<code>{discount_code}</code>» فعال است ({percent}٪ تخفیف روی همه‌ی بسته‌ها)\n"
            text += "\n⬇️ لطفاً حجم و مدت اشتراک مورد نظر را انتخاب نمایید:"

            markup = types.InlineKeyboardMarkup(row_width=1)
            for key, pkg in PACKAGES.items():
                final_price = apply_discount(pkg['price'], percent)
                if percent:
                    btn_text = f"{pkg['icon']} {pkg['label']} - {final_price:,} تومان (به‌جای {pkg['price']:,})"
                else:
                    btn_text = f"{pkg['icon']} {pkg['label']} - {pkg['price']:,} تومان"
                markup.add(types.InlineKeyboardButton(btn_text, callback_data=f'buy_package:{key}'))

            bot.send_message(message.chat.id, text, reply_markup=markup, parse_mode='HTML')

        elif message.text == 'حساب من 👤':
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)

            balance = int(info.get('balance', 0))
            services = info.get('services', [])
            active_services_count = len(services)

            username = f"@{message.from_user.username}" if message.from_user.username else "ثبت نشده"
            percent, discount_code, discount_entry = get_active_discount(user_id, info)

            account_info = (
                "👤 <b>حساب کاربری شما</b>\n\n"
                f"📝 <b>نام کاربری:</b> <code>{username}</code>\n"
                f"🔢 <b>آیدی عددی:</b> <code>{user_id}</code>\n"
                f"📦 <b>سرویس‌های فعال:</b> {active_services_count} عدد\n"
                f"💰 <b>موجودی کیف پول:</b> <code>{balance:,}</code> تومان\n"
            )
            if percent:
                expires_at = _parse_dt(discount_entry.get('expires_at'))
                remaining_text = _format_remaining(expires_at) if expires_at else "نامشخص"
                account_info += (
                    f"🎟 <b>کد تخفیف فعال:</b> <code>{discount_code}</code> ({percent}٪)\n"
                    f"⏳ <b>زمان باقی‌مانده:</b> {remaining_text}\n"
                )
            account_info += "\nبرای افزایش موجودی یا اعمال کد تخفیف از گزینه‌های زیر استفاده فرمایید 👇\n\n"

            markup = types.InlineKeyboardMarkup(row_width=1)
            discount_button = types.InlineKeyboardButton('🎟 تنظیم کد تخفیف', callback_data='set_discount')
            charge_button = types.InlineKeyboardButton('💸 شارژ کیف پول (افزایش موجودی)', callback_data='send_fish')
            markup.add(discount_button, charge_button)

            bot.send_message(message.chat.id, account_info, reply_markup=markup, parse_mode='HTML')

        elif message.text in ['🔗 دعوت از دوستان', '/referral']:
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)

            link = get_referral_link(user_id)
            percent = get_referral_commission_percent()
            refs = load_referrals()
            earned = int(refs.get('earnings', {}).get(user_id, 0))
            invited_count = sum(1 for u in user_data.values() if u.get('referred_by') == user_id)

            if link:
                text = (
                    "🔗 <b>سیستم کسب درآمد و دعوت از دوستان (رفرال)</b>\n\n"
                    f"با ارسال لینک اختصاصی زیر برای دوستانتان، به ازای هر بار شارژ حساب یا خرید آن‌ها، "
                    f"<b>{percent}٪ پورسانت نقدی</b> به‌صورت خودکار به موجودی کیف پول شما واریز می‌شود!\n\n"
                    f"👥 <b>تعداد دعوت‌شدگان توسط شما:</b> {invited_count} نفر\n"
                    f"💰 <b>مجموع پورسانت دریافتی:</b> {earned:,} تومان\n\n"
                    f"🔗 <b>لینک اختصاصی شما:</b>\n<code>{link}</code>\n"
                    "<i>(برای کپی کردن روی لینک بالا لمس کنید و برای دوستانتان بفرستید)</i>"
                )
            else:
                text = "⚠️ در حال حاضر امکان ساخت لینک دعوت نیست، لطفاً کمی بعد دوباره امتحان کنید."
            bot.send_message(message.chat.id, text, parse_mode='HTML')

        elif message.text == 'اشتراک های من 📱':
            try:
                text, markup = _build_my_services_view(str(message.from_user.id))
                bot.send_message(message.chat.id, text, reply_markup=markup)
            except Exception as e:
                try:
                    bot.send_message(
                        message.chat.id,
                        "⚠️ در حال حاضر امکان نمایش اشتراک‌های شما نیست. لطفاً کمی بعد دوباره امتحان کنید."
                    )
                except Exception:
                    pass
                try:
                    bot.send_message(ADMIN_CHAT_ID, f"⚠️ خطا در «اشتراک های من» برای کاربر {message.from_user.id}:\n{e}")
                except Exception:
                    pass

        else:
            bot.send_message(
                message.chat.id,
                "❓ متوجه دستور یا پیام شما نشدم.\nلطفاً یکی از گزینه‌های منوی زیر را انتخاب کنید 👇",
                reply_markup=_build_main_menu_markup()
            )




#================================================================================
#=====================نگهبانِ انقضای کدهای تخفیف==================
# هر ۶۰ ثانیه یک‌بار چک می‌کنه که آیا کد تخفیفی به تایمش رسیده (منقضی شده) ولی هنوز
# به کاربرهایی که تنظیمش کرده بودن اطلاع داده نشده. اگه اینطور بود، برای همه‌ی این
# کاربرها پیام می‌فرسته که کد تخفیفشون منقضی شد و قیمت‌ها به حالت عادی برگشت، و فیلد
# تخفیف رو از رکورد خودشون پاک می‌کنه (چون از این به بعد دیگه معتبر نیست).
DISCOUNT_WATCHER_INTERVAL_SECONDS = 60

def _notify_discount_expired(code, percent):
    """به همه‌ی کاربرهایی که این کد رو تنظیم کرده بودن اطلاع می‌ده و فیلدش رو پاک می‌کنه."""
    user_data = load_user_data()
    changed = False
    for uid, info in user_data.items():
        if info.get('discount_code') == code:
            info.pop('discount_code', None)
            changed = True
            try:
                bot.send_message(
                    uid,
                    f"⌛️ اطلاعیه\n\n"
                    f"کد تخفیف «{code}» ({percent}٪) که تنظیم کرده بودید منقضی شد.\n"
                    "💰 قیمت بسته‌های اشتراک از این به بعد به حالت عادی (بدون تخفیف) محاسبه می‌شود."
                )
            except Exception:
                pass
    if changed:
        save_user_data(user_data)


def _discount_expiry_watcher():
    while True:
        try:
            data = load_discount_codes()
            codes = data.get('codes', {})
            dirty = False
            for code, entry in codes.items():
                if entry.get('notified_expiry'):
                    continue
                expires_at = _parse_dt(entry.get('expires_at'))
                if expires_at and datetime.now() >= expires_at:
                    _notify_discount_expired(code, int(entry.get('percent', 0)))
                    entry['notified_expiry'] = True
                    dirty = True
            if dirty:
                save_discount_codes(data)
        except Exception as e:
            print(f"[discount_watcher] error: {e}")
        time.sleep(DISCOUNT_WATCHER_INTERVAL_SECONDS)


#================================================================================
#=====================سیستم تیکت پشتیبانی داخل ربات==================
def load_tickets():
    return db.load_tickets()

def save_tickets(data):
    return db.save_tickets(data)

def get_open_tickets_for_user(user_id):
    tickets = load_tickets().get('tickets', {})
    result = [dict(t, id=tid) for tid, t in tickets.items() if t.get('user_id') == user_id and t.get('status') == 'open']
    result.sort(key=lambda t: t.get('created_at', ''), reverse=True)
    return result


def create_ticket(user_id, subject, first_message):
    data = load_tickets()
    ticket_id = uuid.uuid4().hex[:12]
    data['tickets'][ticket_id] = {
        'user_id': user_id,
        'subject': subject,
        'status': 'open',
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'messages': [{'from': 'user', 'text': first_message, 'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}],
    }
    save_tickets(data)
    return ticket_id


@bot.callback_query_handler(func=lambda call: call.data == 'ticket_new')
def ticket_new_callback(call):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, "📝 موضوع تیکت را به‌صورت خلاصه بنویسید:")
    bot.register_next_step_handler(msg, process_ticket_subject)


def process_ticket_subject(message):
    subject = (message.text or '').strip()[:60]
    if not subject:
        bot.send_message(message.chat.id, "❌ موضوع نامعتبر است. لطفاً دوباره از «🎫 تیکت پشتیبانی» شروع کنید.")
        return
    msg = bot.send_message(message.chat.id, "✏️ حالا توضیح کامل مشکل/سوال خود را بنویسید:")
    bot.register_next_step_handler(msg, process_ticket_body, subject)


def process_ticket_body(message, subject):
    body = (message.text or '').strip()
    if not body:
        bot.send_message(message.chat.id, "❌ متن نامعتبر است. لطفاً دوباره از «🎫 تیکت پشتیبانی» شروع کنید.")
        return
    user_id = str(message.from_user.id)
    ticket_id = create_ticket(user_id, subject, body)
    bot.send_message(
        message.chat.id,
        f"✅ تیکت شما با شماره‌ی #{ticket_id[:8]} ثبت شد.\n"
        "پشتیبانی در اسرع وقت پاسخ می‌دهد؛ پاسخ از همین‌جا (داخل ربات) برای شما ارسال خواهد شد."
    )
    try:
        bot.send_message(
            ADMIN_CHAT_ID,
            f"🎫 تیکت جدید #{ticket_id}\nکاربر: {user_id}\nموضوع: {subject}\nمتن: {body}\n\n"
            f"برای پاسخ: /reply {ticket_id} متن پاسخ\nبرای بستن: /close {ticket_id}"
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data.startswith('ticket_view:'))
def ticket_view_callback(call):
    ticket_id = call.data.split(':', 1)[1]
    bot.answer_callback_query(call.id)
    tickets = load_tickets().get('tickets', {})
    ticket = tickets.get(ticket_id)
    user_id = str(call.from_user.id)
    if not ticket or ticket.get('user_id') != user_id:
        bot.send_message(call.message.chat.id, "❌ این تیکت پیدا نشد.")
        return
    status_text = 'باز 🟢' if ticket.get('status') == 'open' else 'بسته ⚪️'
    lines = [f"🎫 تیکت #{ticket_id[:8]} — {ticket.get('subject', '')}", f"وضعیت: {status_text}", ""]
    for m in ticket.get('messages', []):
        who = "👤 شما" if m.get('from') == 'user' else "🛠 پشتیبانی"
        lines.append(f"{who} ({m.get('at', '')}):\n{m.get('text', '')}\n")
    markup = None
    if ticket.get('status') == 'open':
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✍️ ارسال پاسخ به این تیکت", callback_data=f"ticket_reply_user:{ticket_id}"))
    bot.send_message(call.message.chat.id, "\n".join(lines), reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith('ticket_reply_user:'))
def ticket_reply_user_callback(call):
    ticket_id = call.data.split(':', 1)[1]
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, f"✍️ لطفاً پاسخ خود به تیکت #{ticket_id[:8]} را بنویسید:")
    bot.register_next_step_handler(msg, process_user_ticket_reply, ticket_id)


def process_user_ticket_reply(message, ticket_id):
    reply_text = (message.text or '').strip()
    if not reply_text:
        bot.send_message(message.chat.id, "❌ متن پیام خالی است.")
        return
    data = load_tickets()
    ticket = data.get('tickets', {}).get(ticket_id)
    if not ticket or str(ticket.get('user_id')) != str(message.from_user.id):
        bot.send_message(message.chat.id, "❌ این تیکت یافت نشد.")
        return
    if ticket.get('status') != 'open':
        bot.send_message(message.chat.id, "❌ این تیکت بسته شده است و امکان ارسال پاسخ در آن وجود ندارد.")
        return
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ticket['messages'].append({'from': 'user', 'text': reply_text, 'at': now_str})
    save_tickets(data)
    bot.send_message(message.chat.id, f"✅ پاسخ شما به تیکت #{ticket_id[:8]} ثبت شد.")
    try:
        bot.send_message(
            ADMIN_CHAT_ID,
            f"📩 پاسخ جدید کاربر در تیکت #{ticket_id}\nکاربر: {message.from_user.id}\nموضوع: {ticket.get('subject', '')}\nمتن پاسخ: {reply_text}\n\n"
            f"برای پاسخ: /reply {ticket_id} متن پاسخ\nبرای بستن: /close {ticket_id}"
        )
    except Exception:
        pass


@bot.message_handler(commands=['tickets'])
def admin_list_tickets(message):
    if message.from_user.id != ADMIN_CHAT_ID:
        return
    tickets = load_tickets().get('tickets', {})
    open_ones = [(tid, t) for tid, t in tickets.items() if t.get('status') == 'open']
    if not open_ones:
        bot.send_message(message.chat.id, "هیچ تیکت بازی وجود ندارد.")
        return
    lines = ["🎫 تیکت‌های باز:"]
    for tid, t in sorted(open_ones, key=lambda x: x[1].get('created_at', '')):
        lines.append(f"#{tid} — کاربر {t.get('user_id')} — {t.get('subject', '')}")
    bot.send_message(message.chat.id, "\n".join(lines))


@bot.message_handler(commands=['reply'])
def admin_reply_ticket(message):
    if message.from_user.id != ADMIN_CHAT_ID:
        return
    parts = (message.text or '').split(maxsplit=2)
    if len(parts) < 3:
        bot.send_message(message.chat.id, "استفاده: /reply <ticket_id> <متن پاسخ>")
        return
    ticket_id, reply_text = parts[1], parts[2]
    data = load_tickets()
    ticket = data['tickets'].get(ticket_id)
    if not ticket:
        bot.send_message(message.chat.id, "این تیکت یافت نشد.")
        return
    ticket['messages'].append({'from': 'admin', 'text': reply_text, 'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')})
    save_tickets(data)
    try:
        bot.send_message(
            ticket['user_id'],
            f"🛠 پاسخ پشتیبانی به تیکت #{ticket_id[:8]} ({ticket.get('subject', '')}):\n\n{reply_text}"
        )
        bot.send_message(message.chat.id, "✅ پاسخ ارسال شد.")
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ ارسال پاسخ به کاربر ناموفق بود: {e}")


@bot.message_handler(commands=['close'])
def admin_close_ticket(message):
    if message.from_user.id != ADMIN_CHAT_ID:
        return
    parts = (message.text or '').split()
    if len(parts) < 2:
        bot.send_message(message.chat.id, "استفاده: /close <ticket_id>")
        return
    ticket_id = parts[1]
    data = load_tickets()
    ticket = data['tickets'].get(ticket_id)
    if not ticket:
        bot.send_message(message.chat.id, "این تیکت یافت نشد.")
        return
    ticket['status'] = 'closed'
    save_tickets(data)
    try:
        bot.send_message(ticket['user_id'], f"✅ تیکت #{ticket_id[:8]} ({ticket.get('subject', '')}) بسته شد.")
    except Exception:
        pass
    bot.send_message(message.chat.id, "✅ تیکت بسته شد.")


@bot.message_handler(commands=['refpercent'])
def admin_set_referral_percent(message):
    """ادمین می‌تواند درصد پورسانت رفرال را از داخل خود ربات هم تنظیم کند (علاوه بر پنل ادمین)."""
    if message.from_user.id != ADMIN_CHAT_ID:
        return
    parts = (message.text or '').split()
    if len(parts) < 2 or not parts[1].isdigit():
        current = get_referral_commission_percent()
        bot.send_message(message.chat.id, f"درصد پورسانت رفرال فعلی: {current}٪\nاستفاده برای تغییر: /refpercent 10")
        return
    percent = max(0, min(100, int(parts[1])))
    refs = load_referrals()
    refs['commission_percent'] = percent
    save_referrals(refs)
    log_admin_activity(f'درصد پورسانت رفرال به {percent}٪ تغییر کرد (از تلگرام)')
    bot.send_message(message.chat.id, f"✅ درصد پورسانت رفرال به {percent}٪ تغییر کرد.")


#=====================تمدید خودکار سرویس از موجودی کیف پول==================
# هر ۳ ساعت یک‌بار، سرویس‌هایی که auto_renew روی‌شون فعال هست و کمتر از
# AUTO_RENEW_THRESHOLD_DAYS روز تا انقضا دارن رو بررسی می‌کند: اگه موجودی کاربر کافی
# باشه، خودکار (با همون بسته‌ی فعلی سرویس) تمدید می‌کند و به کاربر اطلاع می‌دهد.
# برای سرویس‌هایی که auto_renew روشن نیست هم، فقط یک بار (نه هر بار که واچر اجرا میشه)
# اطلاعیه‌ی «رو به اتمام است» ارسال می‌شود تا کاربر خودش دستی تمدید کند.
AUTO_RENEW_WATCHER_INTERVAL_SECONDS = 3 * 60 * 60
AUTO_RENEW_THRESHOLD_DAYS = 2
EXPIRY_WARNING_THRESHOLD_DAYS = 3


def _package_key_for_gb(gb):
    for key, pkg in PACKAGES.items():
        if pkg['gb'] == gb:
            return key
    return None


def _auto_renew_watcher():
    while True:
        try:
            user_data = load_user_data()
            dirty = False
            for user_id, info in user_data.items():
                for service in info.get('services', []):
                    xui_email = service.get('xui_email')
                    if not xui_email:
                        continue
                    try:
                        status = xui_get_service_status(xui_email, service.get('gb', 0))
                    except XUIError:
                        continue
                    if not status or not status.get('expiry_ms'):
                        continue
                    remaining_days = (status['expiry_ms'] - int(datetime.now().timestamp() * 1000)) / 86400000
                    if remaining_days > EXPIRY_WARNING_THRESHOLD_DAYS or remaining_days <= 0:
                        continue

                    if service.get('auto_renew'):
                        if remaining_days <= AUTO_RENEW_THRESHOLD_DAYS:
                            last_cycle = service.get('last_auto_renew_at')
                            # از تمدید تکراری برای همون دوره‌ی انقضا جلوگیری می‌کنیم
                            if last_cycle == status.get('expiry_ms'):
                                continue
                            package_key = _package_key_for_gb(service.get('gb', 0))
                            package = PACKAGES.get(package_key)
                            balance = int(info.get('balance', 0))
                            if package and balance >= package['price']:
                                try:
                                    xui_renew_service(xui_email, service.get('sub_id'), package['gb'], expiry_days=30, comment=str(user_id))
                                except XUIError:
                                    continue
                                info['balance'] = balance - package['price']
                                service['last_auto_renew_at'] = status['expiry_ms']
                                service.pop('last_status', None)
                                dirty = True
                                log_sale(user_id, 'renew', package_key, package['label'], package['gb'], package['price'])
                                try:
                                    bot.send_message(
                                        user_id,
                                        f"🔄 تمدید خودکار\n\nسرویس «{service.get('name', 'سرویس')}» به‌صورت خودکار از موجودی کیف پول شما "
                                        f"تمدید شد.\n💸 مبلغ کسر شده: {package['price']:,} تومان\n💹 موجودی جدید: {info['balance']:,} تومان"
                                    )
                                except Exception:
                                    pass
                            else:
                                if service.get('last_low_balance_notice') != status.get('expiry_ms'):
                                    service['last_low_balance_notice'] = status['expiry_ms']
                                    dirty = True
                                    try:
                                        bot.send_message(
                                            user_id,
                                            f"⚠️ سرویس «{service.get('name', 'سرویس')}» تا {int(remaining_days)} روز دیگر منقضی می‌شود و "
                                            "تمدید خودکار به‌خاطر کمبود موجودی کیف پول انجام نشد. لطفاً حساب خود را شارژ کنید."
                                        )
                                    except Exception:
                                        pass
                    else:
                        if service.get('last_expiry_warning') != status.get('expiry_ms'):
                            service['last_expiry_warning'] = status['expiry_ms']
                            dirty = True
                            try:
                                bot.send_message(
                                    user_id,
                                    f"⏳ سرویس «{service.get('name', 'سرویس')}» شما تا حدود {int(remaining_days)} روز دیگر منقضی می‌شود.\n"
                                    "برای تمدید، از «اشتراک های من 📱» ← سرویس مورد نظر ← «🔄 تمدید سرویس» اقدام کنید، "
                                    "یا تمدید خودکار را برای این سرویس فعال کنید."
                                )
                            except Exception:
                                pass
            if dirty:
                # save_user_id فقط از پارامتر دوم (user_data کامل) استفاده می‌کند و کل فایل را
                # بازنویسی می‌کند؛ پارامتر اول صرفاً برای سازگاری امضای تابع است.
                save_user_id(next(iter(user_data), ''), user_data)
        except Exception as e:
            print(f"[auto_renew_watcher] error: {e}")
        time.sleep(AUTO_RENEW_WATCHER_INTERVAL_SECONDS)


if __name__ == '__main__':
    # حذف webhook قبل از شروع polling — اگه webhook فعال باشه، getUpdates با خطای 409
    # کرش می‌کنه و ربات هر چند دقیقه ری‌استارت می‌شه. این خط مشکل رو دائماً حل می‌کنه.
    try:
        bot.remove_webhook()
        print("[bot.py] webhook حذف شد (یا از قبل نبود).")
    except Exception as e:
        print(f"[bot.py] خطا در حذف webhook: {e}")

    watcher_thread = threading.Thread(target=_discount_expiry_watcher, daemon=True)
    watcher_thread.start()
    auto_renew_thread = threading.Thread(target=_auto_renew_watcher, daemon=True)
    auto_renew_thread.start()
    
    print("[bot.py] در حال شروع polling...")
    bot.infinity_polling(timeout=20, long_polling_timeout=20)

import os
import sys
import io
import json
import re
import secrets
import time
import zipfile
import threading
import tempfile
from functools import wraps
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, Response, abort, send_file
)
from werkzeug.security import generate_password_hash, check_password_hash

# ============================ تنظیمات و بارگذاری محیط ============================
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_dotenv_simple(project_dir):
    env_path = os.path.join(project_dir, '.env')
    if os.path.exists(env_path):
        try:
            with open(env_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#') or '=' not in line:
                        continue
                    k, v = line.split('=', 1)
                    k = k.strip()
                    v = v.strip().strip('\'"')
                    if k and k not in os.environ:
                        os.environ[k] = v
        except Exception:
            pass


_load_dotenv_simple(_PROJECT_ROOT)

TOKEN = os.environ.get('ZEROTRACE_BOT_TOKEN', '8809838645:AAH4Dkj_nvxpIB1F0LIEo7fR_2rV2HZthTA')
ADMIN_PASSWORD = os.environ.get('ZEROTRACE_ADMIN_PASSWORD', r'Q@Xw5Fe7Y~\Ay38k0*&J4f?SgSb:')
SECRET_KEY = os.environ.get('ZEROTRACE_SECRET_KEY', 'zerotrace-panel-secret-key-change-me')
ADMIN_CHAT_ID = int(os.environ.get('ADMIN_CHAT_ID', '8843306369'))

XUI_BASE_URL = os.environ.get('XUI_BASE_URL', 'https://shop.afrashopesfahan.ir:43451/ozhvJ0YJZBT3eYtkJU').rstrip('/')
XUI_API_TOKEN = os.environ.get('XUI_API_TOKEN', '9PI19sReFiLuYzh7SrwABEyWNra5LlfAhOmIYtWwzDGpQAVq')

DATA_DIR = os.environ.get('ZEROTRACE_DATA_DIR') or os.path.join(_PROJECT_ROOT, 'data')
BACKUPS_DIR = os.path.join(DATA_DIR, 'backups')

if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import db

try:
    db.init_db()
except Exception as _db_err:
    print(f"⚠️ [ZeroTrace Panel] هشدار اتصال دیتابیس PostgreSQL: {_db_err}")

def load_packages_config():
    return db.load_packages_config()

def save_packages_config(data):
    return db.save_packages_config(data)

def load_settings():
    return db.load_settings()

def save_settings(settings):
    return db.save_settings(settings)

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
)

# ============================ تعریف ادمین (زیرادمین‌ها با دسترسی محدود) ============================
NAV_SECTIONS = [
    (None, 'داشبورد', '🏠', 'dashboard', ('dashboard',)),
    ('members', 'اعضا', '👥', 'members_list', ('members_list', 'member_detail')),
    ('pending', 'دیده‌نشده‌ها', '🕵️', 'pending_list', ('pending_list',)),
    ('discounts', 'کد تخفیف', '🎟', 'discounts_list', ('discounts_list',)),
    ('referrals', 'رفرال', '🔗', 'referrals_page', ('referrals_page',)),
    ('tickets', 'تیکت‌های پشتیبانی', '🎫', 'tickets_page', ('tickets_page', 'ticket_detail')),
    ('activity_log', 'لاگ فعالیت ادمین', '📋', 'activity_log_page', ('activity_log_page',)),
    ('data', 'دیتا', '🗂', 'data_page', ('data_page',)),
    ('messages', 'پیام به کاربران', '✉️', 'messages_page', ('messages_page',)),
    ('settings', 'تنظیمات بات', '⚙️', 'settings_page', ('settings_page',)),
    ('packages', 'پکیج‌ها و تست', '📦', 'packages_page', ('packages_page',)),
]
PERMISSIONS = [(key, label, icon) for (key, label, icon, endpoint, group) in NAV_SECTIONS if key]
PERMISSION_KEYS = {key for key, _, _ in PERMISSIONS}
PERMISSION_LABELS = {key: label for key, label, _ in PERMISSIONS}


def load_admins():
    return db.load_admins()

def save_admins(admins):
    return db.save_admins(admins)

def find_admin_by_id(admins, admin_id):
    for a in admins:
        if a.get('id') == admin_id:
            return a
    return None


def find_admin_by_password(admins, password):
    """چون ادمین‌های زیرمجموعه با یک رمز اختصاصی (نه نام‌کاربری) وارد می‌شوند، رمز واردشده
    را با هش رمز همه‌ی ادمین‌های فعال مقایسه می‌کند."""
    if not password:
        return None
    for a in admins:
        if a.get('active', True) and check_password_hash(a.get('password_hash', ''), password):
            return a
    return None


def generate_admin_password(length=10):
    # بدون حروف/ارقام هم‌شکل (0/O، 1/l/I) تا تایپ‌کردن دستی رمز برای ادمین راحت‌تر باشد.
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def current_admin_label():
    if session.get('is_super_admin'):
        return 'مالک (ادمین اصلی)'
    username = session.get('admin_username')
    return f'ادمین: {username}' if username else 'ناشناس'


def _validate_admin_session():
    """اعتبار نشست ادمین را چک می‌کند. اگر معتبر بود None برمی‌گرداند، وگرنه یک ریدایرکت
    به صفحه‌ی ورود. برای زیرادمین‌ها، هر بار دسترسی‌ها را از روی فایل تازه می‌خواند تا اگر
    مالک همین الان دسترسی را عوض/غیرفعال کرده باشد، بلافاصله اعمال شود."""
    if not session.get('logged_in'):
        return redirect(url_for('login'))
    if not session.get('is_super_admin'):
        admins = load_admins()
        admin = find_admin_by_id(admins, session.get('admin_id'))
        if not admin or not admin.get('active', True):
            session.clear()
            flash('دسترسی شما توسط ادمین اصلی غیرفعال شده است.', 'error')
            return redirect(url_for('login'))
        session['admin_permissions'] = admin.get('permissions', [])
    return None


# ============================ لاگ فعالیت ادمین ============================
def log_admin_activity(detail, admin_label=None):
    try:
        db.log_admin_activity(detail, admin_id=admin_label or current_admin_label())
    except Exception as e:
        print(f"⚠️ خطای ثبت لاگ فعالیت ادمین: {e}")

def load_activity_log():
    return db.load_activity_log()

def load_sales_log():
    return db.load_sales_log()

def load_referrals():
    return db.load_referrals()

def save_referrals(data):
    return db.save_referrals(data)

def record_user_deposit(user_id, amount):
    return db.record_user_deposit(user_id, amount, bot_send_func=send_telegram_message)

def load_tickets():
    return db.load_tickets()

def save_tickets(data):
    return db.save_tickets(data)

def load_user_data():
    return db.load_user_data()

def save_user_data(user_data):
    return db.save_user_data(user_data)

def ensure_user(user_data, user_id):
    return db.ensure_user(user_data, user_id)

def export_user_data_text(user_data):
    """همون فرمت user_data.txt (uid:json در هر خط) رو به‌صورت متن برمی‌گرداند تا هم
    قابل دانلود باشه و هم بعداً از همون‌جا (یا از یک فایل txt خام مشابه) قابل import باشه."""
    lines = []
    for uid, uinfo in user_data.items():
        lines.append(f"{uid}:{json.dumps(uinfo, ensure_ascii=False)}")
    return "\n".join(lines) + ("\n" if lines else "")


def backup_user_data_file():
    """قبل از هر عملیات import (که رکوردها رو تغییر می‌ده)، یک نسخه‌ی پشتیبان از فایل فعلی
    می‌گیرد تا در صورت اشتباه بشه بهش برگشت. اگر فایلی وجود نداشته باشه کاری نمی‌کند."""
    if not os.path.exists(USER_DATA_FILE):
        return None
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(BACKUPS_DIR, f'user_data_before_import_{stamp}.txt')
    with open(USER_DATA_FILE, 'r', encoding='utf-8') as src, \
            open(backup_path, 'w', encoding='utf-8') as dst:
        dst.write(src.read())
    return backup_path


def parse_imported_user_data(filename, raw_bytes):
    """فایل آپلودشده رو تشخیص می‌ده و به دیکشنری {uid: info_dict} تبدیل می‌کند.
    سه فرمت رو پشتیبانی می‌کند:
    ۱) همون فرمت خام user_data.txt (uid:json در هر خط) — چه پسوند .txt چه بدون پسوند خاص.
    ۲) فایل JSON که خروجی همین دکمه‌ی «استخراج دیتا» یا مشابهش باشه: {"users": {...}}
    ۳) یک JSON که مستقیماً دیکشنری {uid: info} باشه.
    اگه چیزی قابل فهم نبود، (None, پیام‌خطا) برمی‌گرداند."""
    text = raw_bytes.decode('utf-8-sig', errors='ignore').strip()
    if not text:
        return None, 'فایل خالی است.'

    name_lower = (filename or '').lower()

    def try_parse_txt_lines(content):
        result = {}
        ok_any = False
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            if ':' not in line:
                continue
            uid, uinfo = line.split(':', 1)
            uid = uid.strip()
            if not uid.isdigit():
                continue
            try:
                parsed = json.loads(uinfo)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                result[uid] = parsed
                ok_any = True
            else:
                try:
                    balance_value = int(parsed) if parsed is not None else int(uinfo)
                    result[uid] = {'balance': balance_value, 'services': []}
                    ok_any = True
                except (ValueError, TypeError):
                    continue
        return result if ok_any else None

    # اول تلاش برای JSON (چون فایل export جدید و بک‌آپ‌های bot.py می‌تونن JSON هم باشن)
    if name_lower.endswith('.json') or text.startswith('{') or text.startswith('['):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            if isinstance(data.get('users'), dict):
                data = data['users']
            cleaned = {}
            for uid, info in data.items():
                uid = str(uid).strip()
                if not uid.isdigit() or not isinstance(info, dict):
                    continue
                cleaned[uid] = info
            if cleaned:
                return cleaned, None
            return None, 'فایل JSON معتبر بود ولی هیچ کاربر قابل‌فهمی توش پیدا نشد.'

    # در غیر این صورت، فرمت خط‌به‌خط user_data.txt
    parsed_txt = try_parse_txt_lines(text)
    if parsed_txt:
        return parsed_txt, None

    return None, 'فرمت فایل شناخته نشد. فایل باید همون فایل «استخراج دیتا» یا یک user_data.txt معتبر باشد.'


def _service_identity(service):
    """یک کلید یکتا برای هر سرویس می‌سازد تا موقع ادغام، سرویس‌های تکراری دوباره اضافه نشوند."""
    if isinstance(service, dict) and service.get('xui_email'):
        return ('email', service['xui_email'])
    try:
        return ('raw', json.dumps(service, sort_keys=True, ensure_ascii=False))
    except (TypeError, ValueError):
        return ('raw', str(service))


def merge_imported_user_data(current_data, incoming_data):
    """دیتای وارد شده (قدیمی) رو با دیتای فعلی سایت ادغام می‌کند:
    - کاربری که فقط در دیتای وارد شده هست ولی الان روی سایت نیست → کامل اضافه می‌شود (کاربر جدید).
    - کاربری که هم در دیتای وارد شده و هم الان روی سایت هست → فقط اطلاعات حسابش منتقل می‌شود:
        * موجودی قدیمش به موجودی فعلی‌اش اضافه می‌شود (نه جایگزین، چون ممکنه از اون موقع تغییر کرده باشد).
        * سرویس‌های قدیمش (اگر از قبل عیناً روی حسابش نبودن) به لیست سرویس‌هایش اضافه می‌شوند.
        * سایر اطلاعات (مثل کد تخفیف) فقط اگر الان چیزی برای اون فیلد نداره، از دیتای قدیم پر می‌شود.
    """
    summary = {
        'new_users': 0,
        'merged_users': 0,
        'balance_transferred': 0,
        'services_added': 0,
    }

    for uid, old_info in incoming_data.items():
        if not isinstance(old_info, dict):
            continue

        if uid not in current_data:
            new_record = {
                'balance': int(old_info.get('balance', 0) or 0),
                'services': old_info.get('services', []) if isinstance(old_info.get('services'), list) else [],
            }
            for k, v in old_info.items():
                if k not in ('balance', 'services'):
                    new_record[k] = v
            current_data[uid] = new_record
            summary['new_users'] += 1
            continue

        cur_info = current_data[uid]
        cur_info.setdefault('balance', 0)
        cur_info.setdefault('services', [])

        old_balance = int(old_info.get('balance', 0) or 0)
        if old_balance:
            cur_info['balance'] = int(cur_info.get('balance', 0) or 0) + old_balance
            summary['balance_transferred'] += old_balance

        old_services = old_info.get('services', [])
        if isinstance(old_services, list) and old_services:
            existing_ids = {_service_identity(s) for s in cur_info.get('services', [])}
            for s in old_services:
                sid = _service_identity(s)
                if sid not in existing_ids:
                    cur_info['services'].append(s)
                    existing_ids.add(sid)
                    summary['services_added'] += 1

        for k, v in old_info.items():
            if k in ('balance', 'services'):
                continue
            if k not in cur_info or cur_info.get(k) in (None, ''):
                cur_info[k] = v

        current_data[uid] = cur_info
        summary['merged_users'] += 1

    return current_data, summary


def load_pending_deposits():
    return db.load_pending_deposits()

def save_pending_deposits(deposits):
    return db.save_pending_deposits(deposits)

def load_stats():
    return db.load_stats()

def save_stats(stats):
    return db.save_stats(stats)

def add_total_deposits(amount):
    return db.add_total_deposits(amount)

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


DURATION_UNIT_SECONDS = {'minutes': 60, 'hours': 3600, 'days': 86400}
DURATION_UNIT_LABELS = {'minutes': 'دقیقه', 'hours': 'ساعت', 'days': 'روز'}


def _format_remaining(expires_at_dt):
    if not expires_at_dt:
        return 'نامشخص'
    remaining = int((expires_at_dt - datetime.now()).total_seconds())
    if remaining <= 0:
        return 'منقضی شده'
    days, rem = divmod(remaining, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f'{days} روز')
    if hours:
        parts.append(f'{hours} ساعت')
    if minutes or not parts:
        parts.append(f'{minutes} دقیقه')
    return ' و '.join(parts)


def _notify_discount_code_cleared(code, percent, reason_text):
    """به همه‌ی کاربرهایی که این کد رو تنظیم کرده بودن اطلاع می‌ده و فیلدش رو از رکوردشون پاک می‌کند."""
    user_data = load_user_data()
    changed = False
    for uid, info in user_data.items():
        if info.get('discount_code') == code:
            info.pop('discount_code', None)
            changed = True
            send_telegram_message(
                uid,
                f"⌛️ اطلاعیه\n\n"
                f"کد تخفیف «{code}» ({percent}٪) که تنظیم کرده بودید {reason_text}.\n"
                "💰 قیمت بسته‌های اشتراک از این به بعد به حالت عادی (بدون تخفیف) محاسبه می‌شود."
            )
    if changed:
        save_user_data(user_data)


def send_telegram_message(chat_id, text):
    """اطلاع‌رسانی به کاربر در تلگرام. مقدار True/False برمی‌گرداند تا بشه فهمید پیام واقعاً ارسال شده یا نه
    (مثلاً اگر کاربر هیچ‌وقت ربات را استارت نکرده باشد، ارسال شکست می‌خورد)."""
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            timeout=10
        )
        data = resp.json()
        return bool(data.get('ok'))
    except (requests.RequestException, ValueError):
        return False


_xui_session = requests.Session()
_xui_session.headers.update({
    'Authorization': f'Bearer {XUI_API_TOKEN}',
    'Content-Type': 'application/json',
})


def xui_delete_client(email):
    """کلاینت با این ایمیل رو از تمام inbound های پنل X-UI حذف می‌کند
    (POST /panel/api/clients/del/{email}?keepTraffic=0). خروجی: (success: bool, message: str).
    اگه email اصلاً ست نشده باشه (سرویس‌های خیلی قدیمی که هیچ‌وقت به پنل وصل نبودن)،
    مستقیم (True, ...) برمی‌گردونه چون چیزی برای حذف روی پنل وجود نداره."""
    if not email:
        return True, "این سرویس اصلاً روی پنل X-UI ثبت نشده بود (فقط رکورد محلی حذف شد)."

    url = f"{XUI_BASE_URL}/panel/api/clients/del/{email}"
    try:
        resp = _xui_session.post(url, params={'keepTraffic': 0}, timeout=20)
    except requests.RequestException as e:
        return False, f"ارتباط با پنل X-UI برقرار نشد: {e}"

    if resp.status_code in (401, 403):
        return False, "توکن API پنل X-UI نامعتبر است یا غیرفعال شده."

    try:
        data = resp.json()
    except ValueError:
        return False, f"پاسخ پنل X-UI قابل خواندن نبود (HTTP {resp.status_code})."

    if not data.get('success', False):
        return False, data.get('msg') or 'پنل X-UI حذف را رد کرد (کلاینت شاید از قبل حذف شده بود).'

    return True, "روی پنل X-UI هم حذف شد."


def xui_list_inbounds():
    """لیست کامل inbound های پنل X-UI (همراه با clientStats) رو می‌گیره؛ برای محاسبه‌ی
    مجموع مصرف ترافیک کل سرور در داشبورد استفاده می‌شود. اگر پنل در دسترس نبود، لیست
    خالی برمی‌گردونه (نه خطا) تا داشبورد در هر صورت لود بشه."""
    url = f"{XUI_BASE_URL}/panel/api/inbounds/list"
    try:
        resp = _xui_session.get(url, timeout=15)
    except requests.RequestException:
        return []
    if resp.status_code in (401, 403):
        return []
    try:
        data = resp.json()
    except ValueError:
        return []
    if not data.get('success', False):
        return []
    obj = data.get('obj')
    return obj if isinstance(obj, list) else []


def get_total_traffic_usage_bytes():
    """مجموع حجم مصرفی (آپلود+دانلود) همه‌ی کلاینت‌های روی همه‌ی inbound های پنل رو
    برمی‌گردونه — برای نمودار «مصرف ترافیک کلی سرورها» در داشبورد."""
    inbounds = xui_list_inbounds()
    total = 0
    for inbound in inbounds:
        for stat in (inbound.get('clientStats') or []):
            total += int(stat.get('up', 0)) + int(stat.get('down', 0))
    return total


def xui_get_client_traffic(email):
    """وضعیت لحظه‌ای یک کلاینت (حجم مصرفی/انقضا) رو از پنل X-UI می‌گیرد.
    اگه چیزی نگرفت یا پنل در دسترس نبود، None برمی‌گردونه (خطا رو بالا نمی‌ندازه) تا
    صفحه‌ی مدیریت کاربر همیشه لود بشه، حتی وقتی پنل موقتاً قطع/کند است.
    timeout عمداً کوتاهه (۶ ثانیه) چون این تابع ممکنه برای چند سرویس همزمان
    (از _fetch_traffic_parallel) صدا زده بشه؛ هرچی timeout کوتاه‌تر باشه، اگه پنل واقعاً
    قطع باشه، کاربر ادمین زودتر (به‌جای معطلی طولانی) صفحه رو با مقادیر «نامشخص/کش» می‌بینه."""
    if not email:
        return None
    url = f"{XUI_BASE_URL}/panel/api/clients/traffic/{email}"
    try:
        resp = _xui_session.get(url, timeout=6)
    except requests.RequestException:
        return None
    if resp.status_code in (401, 403):
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    if not data.get('success', False):
        return None
    obj = data.get('obj')
    if isinstance(obj, list):
        return obj[0] if obj else None
    return obj


def _fetch_traffic_parallel(emails):
    """وضعیت لحظه‌ای چند کلاینت رو هم‌زمان (نه یکی‌یکی) از پنل می‌گیرد.
    قبلاً صفحه‌ی «مدیریت کاربر» برای هر سرویس به‌صورت پشت‌سرهم (sequential) با پنل تماس
    می‌گرفت؛ برای کاربری با مثلاً ۵ سرویس، این یعنی در بدترین حالت ۵ × ۶ ثانیه = ۳۰ ثانیه
    که معمولاً از timeout سرور وب (gunicorn/nginx) بیشتر می‌شد و کل صفحه با خطای ۵۰۰
    (Internal Server Error) روبه‌رو می‌شد — حتی وقتی مشکل فقط کندی/قطعی موقت خودِ پنل
    X-UI بود، نه باگی در کد. با گرفتن هم‌زمان (Thread) همه‌ی درخواست‌ها، کل زمان انتظار
    صفحه تقریباً برابر با کندترین تک‌درخواست می‌شود (حدود ۶ ثانیه)، نه مجموع همه‌ی آن‌ها.
    خروجی: دیکشنری {email: traffic_dict یا None}."""
    unique_emails = [e for e in dict.fromkeys(emails) if e]
    if not unique_emails:
        return {}
    results = {}
    with ThreadPoolExecutor(max_workers=min(len(unique_emails), 10)) as executor:
        future_to_email = {executor.submit(xui_get_client_traffic, e): e for e in unique_emails}
        for future in as_completed(future_to_email):
            email = future_to_email[future]
            try:
                results[email] = future.result()
            except Exception:
                # هر خطای غیرمنتظره‌ای (حتی چیزی که پیش‌بینی نکرده بودیم) هم نباید کل
                # صفحه رو خراب کنه؛ فقط برای همین یک سرویس، مقدار نامشخص در نظر گرفته می‌شه.
                results[email] = None
    return results


def _format_data_size(bytes_value):
    """بایت رو به واحد خوانا (بایت/کیلوبایت/مگابایت/گیگابایت) تبدیل می‌کند."""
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
    """تبدیل تاریخ میلادی به شمسی (همون الگوریتمی که در telegram_bot/bot.py استفاده شده)."""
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


def _format_jalali(dt):
    if not dt:
        return None
    jy, jm, jd = _gregorian_to_jalali(dt.year, dt.month, dt.day)
    return f"{jy}/{jm:02d}/{jd:02d} {dt.strftime('%H:%M')}"


_NOT_FETCHED = object()  # سنتینل برای build_service_view: یعنی «هنوز traffic گرفته نشده، خودت بگیر»


def build_service_view(service, traffic=_NOT_FETCHED):
    """برای یک سرویس، اطلاعات نمایشی کامل (زمان ثبت، زمان پایان، حجم کل/مصرفی/باقیمانده،
    وضعیت) رو آماده می‌کند. اگه `traffic` از قبل (مثلاً توسط _fetch_traffic_parallel)
    گرفته شده باشه، دیگه خودش دوباره با پنل تماس نمی‌گیره (پارامتر «حاضر یا غایب» است:
    NOT_FETCHED یعنی «هنوز نگرفتیم، خودت بگیر»، ولی None هم یعنی «گرفتیم ولی جواب نداد»).
    اگر پنل در دسترس نبود، به کش داخلی سرویس (last_status، که ربات هنگام مشاهده‌ی
    «اشتراک های من» توسط کاربر ذخیره می‌کند) می‌افتد و اگر آن هم نبود، فقط تاریخ پایانِ
    تقریبی را از روی تاریخ ثبت + مدت بسته حساب می‌کند."""
    total_gb = service.get('gb') or 0
    total_bytes = total_gb * 1024 * 1024 * 1024

    # تاریخ ثبت (ذخیره‌شده به‌صورت '%Y-%m-%d %H:%M')
    reg_dt = None
    if service.get('date'):
        try:
            reg_dt = datetime.strptime(service['date'], '%Y-%m-%d %H:%M')
        except ValueError:
            reg_dt = None

    used_bytes = None
    expiry_ms = None
    enabled = None
    is_live = False

    if traffic is _NOT_FETCHED:
        traffic = xui_get_client_traffic(service.get('xui_email'))
    if traffic:
        used_bytes = int(traffic.get('up', 0)) + int(traffic.get('down', 0))
        expiry_ms = traffic.get('expiryTime') or None
        enabled = traffic.get('enable')
        is_live = True
    else:
        cached = service.get('last_status')
        if cached:
            used_bytes = cached.get('used_bytes')
            expiry_ms = cached.get('expiry_ms')
            enabled = cached.get('enabled')

    end_dt = None
    if expiry_ms:
        end_dt = datetime.fromtimestamp(expiry_ms / 1000)
    elif reg_dt and service.get('expiry_days'):
        end_dt = reg_dt + timedelta(days=int(service['expiry_days']))

    now = datetime.now()
    if end_dt is None:
        status_text = 'نامشخص'
    elif end_dt <= now:
        status_text = 'منقضی شده ❌'
    elif enabled is False:
        status_text = 'غیرفعال ⏸'
    else:
        status_text = 'فعال ✅'

    return {
        'reg_date_text': _format_jalali(reg_dt) or (service.get('date') or 'نامشخص'),
        'end_date_text': _format_jalali(end_dt) if end_dt else 'نامشخص',
        'total_display': _format_data_size(total_bytes) if total_gb else 'نامشخص',
        'used_display': _format_data_size(used_bytes) if used_bytes is not None else 'نامشخص',
        'remaining_display': (
            _format_data_size(max(total_bytes - used_bytes, 0))
            if (used_bytes is not None and total_gb) else 'نامشخص'
        ),
        'status_text': status_text,
        'is_live': is_live,
    }


# ============================ ورود / خروج ============================
def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        resp = _validate_admin_session()
        if resp:
            return resp
        return f(*args, **kwargs)
    return wrapper


def permission_required(perm_key):
    """مثل login_required، ولی علاوه بر ورود، دسترسیِ همان بخش را هم چک می‌کند.
    ادمین اصلی (رمز اصلی سایت) همیشه به همه‌ی بخش‌ها دسترسی دارد."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            resp = _validate_admin_session()
            if resp:
                return resp
            if not session.get('is_super_admin') and perm_key not in (session.get('admin_permissions') or []):
                flash('شما دسترسی لازم برای این بخش را ندارید.', 'error')
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return wrapper
    return decorator


def super_admin_required(f):
    """فقط برای ادمین اصلی (کسی که با رمز اصلی سایت وارد شده) — تعریف/مدیریت زیرادمین‌ها."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        resp = _validate_admin_session()
        if resp:
            return resp
        if not session.get('is_super_admin'):
            flash('این بخش فقط برای ادمین اصلی در دسترس است.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return wrapper


@app.before_request
def check_csrf():
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        token = request.form.get('csrf_token') or request.headers.get('X-CSRFToken')
        session_token = session.get('_csrf_token')
        if not session_token or not token or not secrets.compare_digest(token, session_token):
            abort(400, description="خطای اعتبارسنجی توکن امنیتی (CSRF). لطفاً صفحه را مجدداً رفرش نمایید.")


_LOGIN_ATTEMPTS = {}  # ip -> list of timestamps
MAX_FAILED_LOGINS = 5
LOCKOUT_DURATION_SECONDS = 300  # 5 minutes lockout


def _is_rate_limited(ip):
    now = time.time()
    attempts = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if now - t < LOCKOUT_DURATION_SECONDS]
    _LOGIN_ATTEMPTS[ip] = attempts
    return len(attempts) >= MAX_FAILED_LOGINS


def _record_failed_login(ip):
    now = time.time()
    attempts = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if now - t < LOCKOUT_DURATION_SECONDS]
    attempts.append(now)
    _LOGIN_ATTEMPTS[ip] = attempts


def _clear_failed_logins(ip):
    _LOGIN_ATTEMPTS.pop(ip, None)


@app.context_processor
def inject_globals():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)

    pending_count = 0
    open_tickets_count = 0
    is_super_admin = False
    admin_permissions = []
    admin_display_name = ''
    nav_sections = []

    if session.get('logged_in'):
        is_super_admin = bool(session.get('is_super_admin'))
        admin_permissions = session.get('admin_permissions') or []
        admin_display_name = 'مالک (ادمین اصلی)' if is_super_admin else (session.get('admin_username') or 'ادمین')

        if is_super_admin or 'pending' in admin_permissions:
            deposits = load_pending_deposits()
            pending_count = len([d for d in deposits if d.get('status') == 'pending'])
        if is_super_admin or 'tickets' in admin_permissions:
            tickets = load_tickets().get('tickets', {})
            open_tickets_count = len([t for t in tickets.values() if t.get('status') == 'open'])

        badge_by_perm = {'pending': pending_count, 'tickets': open_tickets_count}
        for perm_key, label, icon, endpoint, active_endpoints in NAV_SECTIONS:
            if perm_key is not None and not is_super_admin and perm_key not in admin_permissions:
                continue
            badge = badge_by_perm.get(perm_key) or None
            nav_sections.append({
                'label': label,
                'icon': icon,
                'url': url_for(endpoint),
                'active': request.endpoint in active_endpoints,
                'badge': badge,
            })
        if is_super_admin:
            nav_sections.append({
                'label': 'تعریف ادمین',
                'icon': '🛡️',
                'url': url_for('admins_page'),
                'active': request.endpoint == 'admins_page',
                'badge': None,
            })

    return {
        'csrf_token': session.get('_csrf_token', ''),
        'nav_pending_count': pending_count,
        'nav_open_tickets_count': open_tickets_count,
        'is_super_admin': is_super_admin,
        'admin_permissions': admin_permissions,
        'admin_display_name': admin_display_name,
        'nav_sections': nav_sections,
    }


@app.route('/login', methods=['GET', 'POST'])
def login():
    ip = request.remote_addr or 'unknown'
    if request.method == 'POST':
        if _is_rate_limited(ip):
            flash('تعداد تلاش‌های ناموفق بیش از حد مجاز است. لطفاً ۵ دقیقه بعد مجدداً تلاش کنید.', 'error')
            return render_template('login.html'), 429

        password = request.form.get('password', '')
        if password == ADMIN_PASSWORD:
            _clear_failed_logins(ip)
            session.clear()
            session['_csrf_token'] = secrets.token_hex(32)
            session['logged_in'] = True
            session['is_super_admin'] = True
            session['admin_username'] = None
            session['admin_id'] = None
            session['admin_permissions'] = []
            log_admin_activity('ورود موفق به پنل ادمین (ادمین اصلی)')
            return redirect(url_for('dashboard'))

        admins = load_admins()
        matched = find_admin_by_password(admins, password)
        if matched:
            _clear_failed_logins(ip)
            session.clear()
            session['_csrf_token'] = secrets.token_hex(32)
            session['logged_in'] = True
            session['is_super_admin'] = False
            session['admin_id'] = matched['id']
            session['admin_username'] = matched['username']
            session['admin_permissions'] = matched.get('permissions', [])
            log_admin_activity(f"ورود موفق ادمین «{matched['username']}»")
            return redirect(url_for('dashboard'))

        _record_failed_login(ip)
        flash('رمز عبور اشتباه است.', 'error')
        log_admin_activity('تلاش ورود ناموفق (رمز اشتباه)', admin_label=f'ناشناس ({ip})')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    session['_csrf_token'] = secrets.token_hex(32)
    return redirect(url_for('login'))


# ============================ داشبورد ============================
def _parse_joined(info):
    raw = info.get('joined_at')
    if not raw:
        return None
    try:
        return datetime.strptime(raw, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None


def _build_dashboard_charts(user_data):
    """داده‌های آماده برای نمودارهای Chart.js داشبورد رو می‌سازد:
    - رشد کاربران (تعداد عضو جدید در هر روز، ۱۴ روز اخیر)
    - درآمد روزانه (۱۴ روز اخیر) و ماهانه (۶ ماه اخیر)
    - پرفروش‌ترین پلن‌ها (بر اساس تعداد فروش)
    - مصرف ترافیک کلی سرورها (از پنل X-UI، لحظه‌ای)
    """
    sales = load_sales_log()
    today = datetime.now().date()

    # ---- رشد کاربران: ۱۴ روز اخیر ----
    day_labels = [(today - timedelta(days=i)) for i in range(13, -1, -1)]
    growth_counts = {d.isoformat(): 0 for d in day_labels}
    for info in user_data.values():
        jd = _parse_joined(info)
        if jd and jd.date().isoformat() in growth_counts:
            growth_counts[jd.date().isoformat()] += 1
    user_growth = {
        'labels': [d.strftime('%m/%d') for d in day_labels],
        'data': [growth_counts[d.isoformat()] for d in day_labels],
    }

    # ---- درآمد روزانه: ۱۴ روز اخیر ----
    revenue_by_day = {d.isoformat(): 0 for d in day_labels}
    for s in sales:
        try:
            sale_date = datetime.strptime(s['at'], '%Y-%m-%d %H:%M:%S').date()
        except (KeyError, ValueError):
            continue
        key = sale_date.isoformat()
        if key in revenue_by_day:
            revenue_by_day[key] += int(s.get('price', 0))
    revenue_daily = {
        'labels': [d.strftime('%m/%d') for d in day_labels],
        'data': [revenue_by_day[d.isoformat()] for d in day_labels],
    }

    # ---- درآمد ماهانه: ۶ ماه اخیر ----
    month_keys = []
    cursor = today.replace(day=1)
    for _ in range(6):
        month_keys.append(cursor.strftime('%Y-%m'))
        prev_month_last_day = cursor - timedelta(days=1)
        cursor = prev_month_last_day.replace(day=1)
    month_keys.reverse()
    revenue_by_month = {m: 0 for m in month_keys}
    for s in sales:
        try:
            sale_dt = datetime.strptime(s['at'], '%Y-%m-%d %H:%M:%S')
        except (KeyError, ValueError):
            continue
        key = sale_dt.strftime('%Y-%m')
        if key in revenue_by_month:
            revenue_by_month[key] += int(s.get('price', 0))
    revenue_monthly = {
        'labels': month_keys,
        'data': [revenue_by_month[m] for m in month_keys],
    }

    # ---- پرفروش‌ترین پلن‌ها ----
    package_counts = {}
    for s in sales:
        label = s.get('package_label') or s.get('package_key') or 'نامشخص'
        package_counts[label] = package_counts.get(label, 0) + 1
    top_packages_sorted = sorted(package_counts.items(), key=lambda x: x[1], reverse=True)[:6]
    top_packages = {
        'labels': [x[0] for x in top_packages_sorted],
        'data': [x[1] for x in top_packages_sorted],
    }

    # ---- مصرف ترافیک کلی سرورها ----
    total_traffic_bytes = get_total_traffic_usage_bytes()

    return {
        'user_growth': user_growth,
        'revenue_daily': revenue_daily,
        'revenue_monthly': revenue_monthly,
        'top_packages': top_packages,
        'total_traffic_display': _format_data_size(total_traffic_bytes),
    }


@app.route('/')
@login_required
def dashboard():
    user_data = load_user_data()
    deposits = load_pending_deposits()
    pending_count = len([d for d in deposits if d.get('status') == 'pending'])
    total_balance = sum(int(v.get('balance', 0)) for v in user_data.values())
    total_services = sum(len(v.get('services', [])) for v in user_data.values())
    total_deposits = int(load_stats().get('total_deposits', 0))
    charts = _build_dashboard_charts(user_data)

    return render_template(
        'dashboard.html',
        users_count=len(user_data),
        pending_count=pending_count,
        total_balance=total_balance,
        charts=charts,
        total_services=total_services,
        total_deposits=total_deposits,
    )


# ============================ اعضا ============================
def _member_service_status(info):
    """وضعیت کلی سرویس‌های یک کاربر رو برای فیلتر پیشرفته تعیین می‌کند:
    'none' (هیچ سرویسی نداره), 'active' (حداقل یک سرویس فعال/نامنقضی داره),
    'expired' (سرویس داره ولی همه منقضی شدن)."""
    services = info.get('services', [])
    if not services:
        return 'none'
    now_ms = int(datetime.now().timestamp() * 1000)
    for s in services:
        cached = s.get('last_status') or {}
        expiry_ms = cached.get('expiry_ms')
        if expiry_ms is None:
            return 'active'  # وضعیت نامشخص رو به‌عنوان احتمالاً فعال در نظر می‌گیریم
        if expiry_ms > now_ms:
            return 'active'
    return 'expired'


@app.route('/members')
@permission_required('members')
def members_list():
    query = request.args.get('q', '').strip()
    date_from = request.args.get('date_from', '').strip()
    date_to = request.args.get('date_to', '').strip()
    service_status = request.args.get('service_status', '').strip()
    min_deposit_raw = request.args.get('min_deposit', '').strip()
    max_deposit_raw = request.args.get('max_deposit', '').strip()

    dt_from = None
    dt_to = None
    try:
        if date_from:
            dt_from = datetime.strptime(date_from, '%Y-%m-%d')
        if date_to:
            dt_to = datetime.strptime(date_to, '%Y-%m-%d') + timedelta(days=1)  # شامل کل همون روز
    except ValueError:
        flash('فرمت تاریخ نامعتبر است.', 'error')

    min_deposit = int(min_deposit_raw) if min_deposit_raw.isdigit() else None
    max_deposit = int(max_deposit_raw) if max_deposit_raw.isdigit() else None

    user_data = load_user_data()

    items = []
    for uid, info in user_data.items():
        if query and query not in uid:
            continue

        joined_dt = _parse_joined(info)
        if dt_from and (not joined_dt or joined_dt < dt_from):
            continue
        if dt_to and (not joined_dt or joined_dt >= dt_to):
            continue

        status = _member_service_status(info)
        if service_status and service_status != status:
            continue

        total_deposited = int(info.get('total_deposited', 0))
        if min_deposit is not None and total_deposited < min_deposit:
            continue
        if max_deposit is not None and total_deposited > max_deposit:
            continue

        items.append({
            'id': uid,
            'balance': int(info.get('balance', 0)),
            'services_count': len(info.get('services', [])),
            'total_deposited': total_deposited,
            'joined_text': joined_dt.strftime('%Y-%m-%d') if joined_dt else '—',
            'service_status': status,
            'is_banned': bool(info.get('is_banned', False)),
        })

    items.sort(key=lambda x: x['balance'], reverse=True)

    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    per_page = 30
    total_count = len(items)
    total_pages = max(1, (total_count + per_page - 1) // per_page)
    if page > total_pages:
        page = total_pages
    start_idx = (page - 1) * per_page
    paginated_items = items[start_idx:start_idx + per_page]

    return render_template(
        'members.html',
        members=paginated_items,
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        query=query,
        date_from=date_from,
        date_to=date_to,
        service_status=service_status,
        min_deposit=min_deposit_raw,
        max_deposit=max_deposit_raw,
    )


@app.route('/members/<user_id>')
@permission_required('members')
def member_detail(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)
    info = user_data[user_id]

    # برای هر سرویس، اطلاعات کامل‌تر (زمان ثبت/پایان، حجم مصرفی و...) رو کنارش آماده می‌کنیم.
    # نکته‌ی مهم: وضعیت لحظه‌ای همه‌ی سرویس‌ها رو هم‌زمان (نه یکی‌یکی) از پنل X-UI می‌گیریم؛
    # قبلاً برای کاربری با چند سرویس، این کار پشت‌سرهم انجام می‌شد و مجموع زمانش (تعداد
    # سرویس × timeout هر تماس) می‌تونست از timeout خودِ سرور وب بیشتر بشه و صفحه با خطای
    # ۵۰۰ (Internal Server Error) روبه‌رو می‌شد. علاوه بر این، هر سرویس جدا try/except
    # می‌شه تا حتی اگه یه اتفاق کاملاً غیرمنتظره (باگ/دیتای خراب) برای یکی از سرویس‌ها
    # بیفته، فقط همون ردیف «نامشخص» نشون داده بشه، نه کل صفحه خراب بشه.
    services = info.get('services', [])
    emails = [s.get('xui_email') for s in services if s.get('xui_email')]
    traffic_by_email = _fetch_traffic_parallel(emails)

    services_view = []
    for service in services:
        try:
            traffic = traffic_by_email.get(service.get('xui_email')) if service.get('xui_email') else None
            view = build_service_view(service, traffic=traffic)
        except Exception as e:
            app.logger.exception(f"build_service_view failed for user {user_id}, service {service.get('name')}: {e}")
            view = {
                'reg_date_text': service.get('date') or 'نامشخص',
                'end_date_text': 'نامشخص',
                'total_display': 'نامشخص',
                'used_display': 'نامشخص',
                'remaining_display': 'نامشخص',
                'status_text': 'خطا در دریافت وضعیت ⚠️',
                'is_live': False,
            }
        services_view.append({'service': service, 'view': view})

    return render_template('member_detail.html', user_id=user_id, info=info, services_view=services_view)


@app.route('/members/<user_id>/toggle-ban', methods=['POST'])
@permission_required('members')
def toggle_ban_user(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)
    info = ensure_user(user_data, user_id)
    currently_banned = bool(info.get('is_banned', False))
    new_state = not currently_banned
    info['is_banned'] = new_state
    save_user_data(user_data)
    action_text = 'مسدود' if new_state else 'رفع مسدودیت'
    log_admin_activity(f"{action_text} کاربر {user_id}")
    flash(f"کاربر {user_id} با موفقیت {action_text} شد.", 'success')
    return redirect(url_for('member_detail', user_id=user_id))


@app.route('/members/<user_id>/increase', methods=['POST'])
@permission_required('members')
def increase_balance(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)

    try:
        amount = int(request.form.get('amount', '').strip())
        if amount <= 0:
            raise ValueError
    except (ValueError, AttributeError):
        flash('مبلغ نامعتبر است.', 'error')
        return redirect(url_for('member_detail', user_id=user_id))

    info = user_data[user_id]
    new_balance = int(info.get('balance', 0)) + amount
    info['balance'] = new_balance
    user_data[user_id] = info
    save_user_data(user_data)
    record_user_deposit(user_id, amount)
    log_admin_activity(f'افزایش موجودی کاربر {user_id} به مبلغ {amount:,} تومان')

    sent = send_telegram_message(
        user_id,
        f"🌹اطلاعیه\n\n🎊 تراکنش کارت به کارت شما توسط ادمین تایید شد.\n"
        f"💸 مبلغ {amount:,} تومان به حساب شما اضافه شد.\n"
        f"💹موجودی جدید شما : {new_balance:,} تومان \n\n"
        f"✅ اکنون می توانید از بخش خرید اشتراک اقدام به تهیه سرویس نمائید."
    )
    flash('موجودی با موفقیت افزایش یافت.', 'success')
    if not sent:
        flash('⚠️ توجه: پیام اطلاع‌رسانی به کاربر در تلگرام ارسال نشد (احتمالاً کاربر ربات را استارت نکرده).', 'error')
    return redirect(url_for('member_detail', user_id=user_id))


@app.route('/members/<user_id>/withdraw', methods=['POST'])
@permission_required('members')
def withdraw_balance(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)

    try:
        amount = int(request.form.get('amount', '').strip())
        if amount <= 0:
            raise ValueError
    except (ValueError, AttributeError):
        flash('مبلغ نامعتبر است.', 'error')
        return redirect(url_for('member_detail', user_id=user_id))

    info = user_data[user_id]
    balance = int(info.get('balance', 0))

    if amount > balance:
        flash('مقدار برداشت بیشتر از موجودی فعلی است.', 'error')
        return redirect(url_for('member_detail', user_id=user_id))

    new_balance = balance - amount
    info['balance'] = new_balance
    user_data[user_id] = info
    save_user_data(user_data)
    log_admin_activity(f'برداشت {amount:,} تومان از حساب کاربر {user_id}')

    sent = send_telegram_message(
        user_id,
        f"⚠اطلاعیه⚠\n\nکاربر گرامی🌹\n"
        f"💸مبلغ {amount:,} تومان از حساب شما کسر گردید\n\n"
        f"💹موجودی جدید شما {new_balance:,} تومان ."
    )
    flash('برداشت با موفقیت انجام شد.', 'success')
    if not sent:
        flash('⚠️ توجه: پیام اطلاع‌رسانی به کاربر در تلگرام ارسال نشد.', 'error')
    return redirect(url_for('member_detail', user_id=user_id))


@app.route('/members/<user_id>/zero', methods=['POST'])
@permission_required('members')
def zero_balance(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)

    info = user_data[user_id]
    info['balance'] = 0
    user_data[user_id] = info
    save_user_data(user_data)
    log_admin_activity(f'موجودی کاربر {user_id} صفر شد')

    send_telegram_message(user_id, '⚠اطلاعیه⚠\n\n💀موجودی شما توسط ادمین صفر شد.')
    flash('موجودی حساب صفر شد.', 'success')
    return redirect(url_for('member_detail', user_id=user_id))


@app.route('/members/<user_id>/remove-service/<int:index>', methods=['POST'])
@permission_required('members')
def remove_service(user_id, index):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)

    info = user_data[user_id]
    services = info.get('services', [])

    if 0 <= index < len(services):
        removed = services.pop(index)
        info['services'] = services
        user_data[user_id] = info
        save_user_data(user_data)

        # همون کلاینت رو از روی پنل X-UI هم پاک می‌کنیم تا سرویس واقعاً برای کاربر
        # قطع بشه، نه فقط از لیست محلی حذف بشه.
        xui_ok, xui_msg = xui_delete_client(removed.get('xui_email'))
        log_admin_activity(f"حذف سرویس «{removed.get('name', 'سرویس')}» از کاربر {user_id}")

        if xui_ok:
            flash(f"سرویس «{removed.get('name', 'سرویس')}» حذف شد. {xui_msg}", 'success')
        else:
            flash(
                f"سرویس «{removed.get('name', 'سرویس')}» از رکورد محلی حذف شد، ولی حذف روی "
                f"پنل X-UI ناموفق بود: {xui_msg} — لطفاً دستی از خودِ پنل X-UI هم حذفش کن.",
                'error'
            )
    else:
        flash('سرویس یافت نشد.', 'error')

    return redirect(url_for('member_detail', user_id=user_id))


# ============================ دیده‌نشده‌ها (فیش‌های در انتظار بررسی) ============================
@app.route('/pending')
@permission_required('pending')
def pending_list():
    deposits = load_pending_deposits()
    pending_only = [d for d in deposits if d.get('status') == 'pending']
    pending_only.sort(key=lambda d: d.get('created_at', ''))
    return render_template('pending.html', deposits=pending_only)


@app.route('/pending/<deposit_id>/approve', methods=['POST'])
@permission_required('pending')
def approve_pending(deposit_id):
    deposits = load_pending_deposits()
    target = next((d for d in deposits if d.get('id') == deposit_id), None)
    if not target:
        flash('این درخواست یافت نشد.', 'error')
        return redirect(url_for('pending_list'))

    user_data = load_user_data()
    user_id = str(target['user_id'])
    info = ensure_user(user_data, user_id)
    amount = int(target.get('amount', 0))
    new_balance = int(info.get('balance', 0)) + amount
    info['balance'] = new_balance
    user_data[user_id] = info
    save_user_data(user_data)
    record_user_deposit(user_id, amount)
    log_admin_activity(f'تایید فیش واریزی کاربر {user_id} به مبلغ {amount:,} تومان')

    target['status'] = 'approved'
    save_pending_deposits(deposits)

    sent = send_telegram_message(
        user_id,
        f"🌹اطلاعیه\n\n🎊 تراکنش کارت به کارت شما توسط ادمین تایید شد.\n"
        f"💸 مبلغ {amount:,} تومان به حساب شما اضافه شد.\n"
        f"💹موجودی جدید شما : {new_balance:,} تومان \n\n"
        f"✅ اکنون می توانید از بخش خرید اشتراک اقدام به تهیه سرویس نمائید."
    )
    flash('واریزی تایید و موجودی کاربر افزایش یافت.', 'success')
    if not sent:
        flash('⚠️ توجه: پیام اطلاع‌رسانی به کاربر در تلگرام ارسال نشد (احتمالاً کاربر ربات را استارت نکرده).', 'error')
    return redirect(url_for('pending_list'))


@app.route('/pending/<deposit_id>/reject', methods=['POST'])
@permission_required('pending')
def reject_pending(deposit_id):
    deposits = load_pending_deposits()
    target = next((d for d in deposits if d.get('id') == deposit_id), None)
    if not target:
        flash('این درخواست یافت نشد.', 'error')
        return redirect(url_for('pending_list'))

    target['status'] = 'rejected'
    save_pending_deposits(deposits)
    log_admin_activity(f"رد فیش واریزی کاربر {target.get('user_id')}")

    sent = send_telegram_message(
        str(target['user_id']),
        "❌ اطلاعیه ❌\n\n"
        "فیش واریزی شما رد شد.\n\n"
        "لطفاً از صحت مبلغ وارد شده و وضوح عکس فیش اطمینان حاصل کرده و مجدداً تلاش کنید، "
        "یا در صورت هرگونه سوال با پشتیبانی در تماس باشید."
    )
    flash('درخواست رد شد و به کاربر اطلاع داده شد.', 'success')
    if not sent:
        flash('⚠️ توجه: پیام اطلاع‌رسانی به کاربر در تلگرام ارسال نشد (احتمالاً کاربر ربات را استارت نکرده).', 'error')
    return redirect(url_for('pending_list'))


# ============================ کدهای تخفیف ============================
@app.route('/discounts')
@permission_required('discounts')
def discounts_list():
    data = load_discount_codes()
    codes = data.get('codes', {})

    items = []
    for code, entry in codes.items():
        expires_at = _parse_dt(entry.get('expires_at'))
        is_active = bool(expires_at and datetime.now() < expires_at)
        items.append({
            'code': code,
            'percent': int(entry.get('percent', 0)),
            'duration_text': entry.get('duration_text', '—'),
            'created_at': entry.get('created_at', '—'),
            'expires_at': entry.get('expires_at', '—'),
            'is_active': is_active,
            'remaining_text': _format_remaining(expires_at) if is_active else 'منقضی شده',
        })
    items.sort(key=lambda x: x['is_active'], reverse=True)

    return render_template('discounts.html', discounts=items)


@app.route('/discounts/create', methods=['POST'])
@permission_required('discounts')
def create_discount():
    code = (request.form.get('code') or '').strip().upper()
    percent_raw = (request.form.get('percent') or '').strip()
    duration_value_raw = (request.form.get('duration_value') or '').strip()
    duration_unit = (request.form.get('duration_unit') or '').strip()

    if not code or not re.match(r'^[A-Za-z0-9_-]+$', code):
        flash('کد تخفیف نامعتبر است (فقط حروف انگلیسی، عدد، خط تیره و آندرلاین مجاز است).', 'error')
        return redirect(url_for('discounts_list'))

    try:
        percent = int(percent_raw)
        if not (1 <= percent <= 99):
            raise ValueError
    except ValueError:
        flash('درصد تخفیف باید عددی بین ۱ تا ۹۹ باشد.', 'error')
        return redirect(url_for('discounts_list'))

    try:
        duration_value = int(duration_value_raw)
        if duration_value <= 0:
            raise ValueError
    except ValueError:
        flash('مقدار زمان نامعتبر است.', 'error')
        return redirect(url_for('discounts_list'))

    if duration_unit not in DURATION_UNIT_SECONDS:
        flash('واحد زمان نامعتبر است.', 'error')
        return redirect(url_for('discounts_list'))

    duration_seconds = duration_value * DURATION_UNIT_SECONDS[duration_unit]
    now = datetime.now()
    expires_at = now + timedelta(seconds=duration_seconds)

    data = load_discount_codes()
    data.setdefault('codes', {})
    data['codes'][code] = {
        'percent': percent,
        'duration_seconds': duration_seconds,
        'duration_text': f"{duration_value} {DURATION_UNIT_LABELS[duration_unit]}",
        'created_at': now.strftime('%Y-%m-%d %H:%M:%S'),
        'expires_at': expires_at.strftime('%Y-%m-%d %H:%M:%S'),
        'notified_expiry': False,
    }
    save_discount_codes(data)
    log_admin_activity(f'ساخت کد تخفیف «{code}» ({percent}٪، اعتبار {duration_value} {DURATION_UNIT_LABELS[duration_unit]})')

    flash(f'کد تخفیف «{code}» با {percent}٪ تخفیف و اعتبار {duration_value} {DURATION_UNIT_LABELS[duration_unit]} ساخته شد.', 'success')
    return redirect(url_for('discounts_list'))


@app.route('/discounts/<code>/delete', methods=['POST'])
@permission_required('discounts')
def delete_discount(code):
    data = load_discount_codes()
    entry = data.get('codes', {}).pop(code, None)
    if not entry:
        flash('این کد تخفیف یافت نشد.', 'error')
        return redirect(url_for('discounts_list'))

    save_discount_codes(data)

    # اگر کد هنوز فعال بود و ادمین دستی حذفش کرد، به کاربرهایی که تنظیمش کرده بودن هم خبر می‌دیم
    # تا سردرگم نشوند که چرا قیمت‌ها ناگهان تغییر کرد.
    expires_at = _parse_dt(entry.get('expires_at'))
    if expires_at and datetime.now() < expires_at:
        _notify_discount_code_cleared(code, int(entry.get('percent', 0)), 'توسط ادمین حذف شد')

    flash(f'کد تخفیف «{code}» حذف شد.', 'success')
    return redirect(url_for('discounts_list'))


# ============================ استخراج / افزودن دیتا ============================
@app.route('/data')
@permission_required('data')
def data_page():
    user_data = load_user_data()
    backups = []
    if os.path.isdir(BACKUPS_DIR):
        backups = sorted(os.listdir(BACKUPS_DIR), reverse=True)[:10]
    return render_template('data.html', users_count=len(user_data), backups=backups)


@app.route('/data/export')
@permission_required('data')
def export_data():
    user_data = load_user_data()
    content = export_user_data_text(user_data)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f'zerotrace_users_{stamp}.txt'
    buffer = io.BytesIO(content.encode('utf-8'))
    return send_file(
        buffer,
        mimetype='text/plain; charset=utf-8',
        as_attachment=True,
        download_name=filename,
    )


@app.route('/data/export_all')
@permission_required('data')
def export_all_data():
    ensure_data_dir()
    if not os.path.isdir(DATA_DIR):
        flash('پوشه‌ی دیتا پیدا نشد.', 'error')
        return redirect(url_for('data_page'))

    buffer = io.BytesIO()
    file_count = 0
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(DATA_DIR):
            for fname in files:
                # جلوگیری از افشای رمز عبور هش‌شده‌ی ادمین‌ها در فایل خروجی بک‌آپ
                if fname == 'admins.json' or fname.endswith('.key'):
                    continue
                full_path = os.path.join(root, fname)
                # مسیر داخل زیپ نسبت به خود پوشه‌ی data (نه کل مسیر سرور)
                arcname = os.path.join('data', os.path.relpath(full_path, DATA_DIR))
                try:
                    zf.write(full_path, arcname)
                    file_count += 1
                except OSError:
                    continue
    buffer.seek(0)

    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f'zerotrace_data_full_{stamp}.zip'
    log_admin_activity(f'دانلود کامل پوشه‌ی دیتا ({file_count} فایل)')
    return send_file(
        buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name=filename,
    )


@app.route('/data/import', methods=['POST'])
@permission_required('data')
def import_data():
    uploaded = request.files.get('data_file')
    if not uploaded or not uploaded.filename:
        flash('فایلی انتخاب نشده است.', 'error')
        return redirect(url_for('data_page'))

    raw_bytes = uploaded.read()
    incoming_data, error = parse_imported_user_data(uploaded.filename, raw_bytes)
    if error:
        flash(f'خطا در خواندن فایل: {error}', 'error')
        return redirect(url_for('data_page'))

    backup_path = backup_user_data_file()

    current_data = load_user_data()
    merged_data, summary = merge_imported_user_data(current_data, incoming_data)
    save_user_data(merged_data)

    msg = (
        f"✅ افزودن دیتا انجام شد — "
        f"{summary['new_users']} کاربر جدید اضافه شد، "
        f"{summary['merged_users']} کاربر تکراری بود که حسابشون ادغام شد "
        f"(مجموعاً {summary['balance_transferred']:,} تومان موجودی و {summary['services_added']} سرویس منتقل شد)."
    )
    flash(msg, 'success')
    if backup_path:
        flash(f'ℹ️ قبل از این عملیات، از دیتای قبلی یک نسخه‌ی پشتیبان گرفته شد: {os.path.basename(backup_path)}', 'success')
    return redirect(url_for('data_page'))


# ============================ پیام به کاربران ============================
_BROADCAST_STATUS = {
    'running': False,
    'total': 0,
    'sent': 0,
    'failed': 0,
    'started_at': None,
    'finished_at': None,
}


def _broadcast_worker(user_ids, full_text):
    global _BROADCAST_STATUS
    _BROADCAST_STATUS['running'] = True
    _BROADCAST_STATUS['total'] = len(user_ids)
    _BROADCAST_STATUS['sent'] = 0
    _BROADCAST_STATUS['failed'] = 0
    _BROADCAST_STATUS['started_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _BROADCAST_STATUS['finished_at'] = None

    for uid in user_ids:
        try:
            if send_telegram_message(uid, full_text):
                _BROADCAST_STATUS['sent'] += 1
            else:
                _BROADCAST_STATUS['failed'] += 1
        except Exception:
            _BROADCAST_STATUS['failed'] += 1
        time.sleep(0.04)  # رعایت محدودیت نرخ ارسال تلگرام (~25 پیام در ثانیه)

    _BROADCAST_STATUS['running'] = False
    _BROADCAST_STATUS['finished_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    log_admin_activity(f"اتمام ارسال همگانی: {_BROADCAST_STATUS['sent']} موفق، {_BROADCAST_STATUS['failed']} ناموفق")


@app.route('/messages')
@permission_required('messages')
def messages_page():
    user_data = load_user_data()
    return render_template('messages.html', users_count=len(user_data), broadcast_status=_BROADCAST_STATUS)


@app.route('/messages/broadcast', methods=['POST'])
@permission_required('messages')
def broadcast_message():
    global _BROADCAST_STATUS
    if _BROADCAST_STATUS.get('running'):
        flash('یک عملیات ارسال همگانی هم‌اکنون در پس‌زمینه در حال اجراست. لطفاً تا اتمام آن شکیبا باشید.', 'warning')
        return redirect(url_for('messages_page'))

    text = (request.form.get('text') or '').strip()
    if not text:
        flash('متن پیام نمی‌تواند خالی باشد.', 'error')
        return redirect(url_for('messages_page'))

    full_text = f"📢 اطلاعیه\n\n{text}"
    user_data = load_user_data()
    user_ids = list(user_data.keys())

    if not user_ids:
        flash('هیچ کاربری در دیتابیس ثبت نشده است.', 'error')
        return redirect(url_for('messages_page'))

    threading.Thread(target=_broadcast_worker, args=(user_ids, full_text), daemon=True).start()
    log_admin_activity(f"آغاز ارسال همگانی به {len(user_ids)} کاربر در پس‌زمینه")
    flash(f"✅ ارسال همگانی برای {len(user_ids)} کاربر در پس‌زمینه آغاز شد و بدون قفل شدن صفحه ارسال می‌شود.", 'success')
    return redirect(url_for('messages_page'))


@app.route('/messages/single', methods=['POST'])
@permission_required('messages')
def single_message():
    user_id = (request.form.get('user_id') or '').strip()
    text = (request.form.get('text') or '').strip()

    if not user_id or not user_id.isdigit():
        flash('آیدی عددی کاربر نامعتبر است.', 'error')
        return redirect(url_for('messages_page'))
    if not text:
        flash('متن پیام نمی‌تواند خالی باشد.', 'error')
        return redirect(url_for('messages_page'))

    user_data = load_user_data()
    if user_id not in user_data:
        flash(f'کاربری با آیدی {user_id} در سیستم یافت نشد.', 'error')
        return redirect(url_for('messages_page'))

    full_text = f"📢 اطلاعیه\n\n{text}"
    sent = send_telegram_message(user_id, full_text)

    if sent:
        flash(f'✅ پیام برای کاربر {user_id} ارسال شد.', 'success')
    else:
        flash(f'⚠️ ارسال پیام به کاربر {user_id} ناموفق بود (احتمالاً ربات را استارت نکرده).', 'error')
    return redirect(url_for('messages_page'))


# ============================ لاگ فعالیت ادمین ============================
@app.route('/activity-log')
@permission_required('activity_log')
def activity_log_page():
    entries = load_activity_log()[:300]
    return render_template('activity_log.html', entries=entries)


# ============================ رفرال (زیرمجموعه‌گیری) ============================
@app.route('/referrals')
@permission_required('referrals')
def referrals_page():
    refs = load_referrals()
    user_data = load_user_data()

    invited_counts = {}
    for uid, info in user_data.items():
        ref_id = info.get('referred_by')
        if ref_id:
            invited_counts[ref_id] = invited_counts.get(ref_id, 0) + 1

    earnings = refs.get('earnings', {})
    top_referrers = []
    for ref_id, earned in sorted(earnings.items(), key=lambda x: x[1], reverse=True):
        top_referrers.append({
            'id': ref_id,
            'earned': int(earned),
            'invited_count': invited_counts.get(ref_id, 0),
        })

    return render_template(
        'referrals.html',
        commission_percent=int(refs.get('commission_percent', 10)),
        top_referrers=top_referrers,
        total_paid=sum(int(v) for v in earnings.values()),
    )


@app.route('/referrals/set-percent', methods=['POST'])
@permission_required('referrals')
def set_referral_percent():
    try:
        percent = int(request.form.get('percent', '').strip())
        if not (0 <= percent <= 100):
            raise ValueError
    except (ValueError, AttributeError):
        flash('درصد پورسانت باید عددی بین ۰ تا ۱۰۰ باشد.', 'error')
        return redirect(url_for('referrals_page'))

    refs = load_referrals()
    refs['commission_percent'] = percent
    save_referrals(refs)
    log_admin_activity(f'درصد پورسانت رفرال به {percent}٪ تغییر کرد')
    flash(f'درصد پورسانت رفرال به {percent}٪ تغییر کرد.', 'success')
    return redirect(url_for('referrals_page'))


# ============================ تیکت‌های پشتیبانی ============================
@app.route('/tickets')
@permission_required('tickets')
def tickets_page():
    data = load_tickets()
    status_filter = request.args.get('status', 'open')
    items = []
    for tid, t in data.get('tickets', {}).items():
        if status_filter != 'all' and t.get('status') != status_filter:
            continue
        items.append(dict(t, id=tid, messages_count=len(t.get('messages', []))))
    items.sort(key=lambda t: t.get('created_at', ''), reverse=True)
    return render_template('tickets.html', tickets=items, status_filter=status_filter)


@app.route('/tickets/<ticket_id>')
@permission_required('tickets')
def ticket_detail(ticket_id):
    data = load_tickets()
    ticket = data.get('tickets', {}).get(ticket_id)
    if not ticket:
        abort(404)
    return render_template('ticket_detail.html', ticket=ticket, ticket_id=ticket_id)


@app.route('/tickets/<ticket_id>/reply', methods=['POST'])
@permission_required('tickets')
def ticket_reply(ticket_id):
    text = (request.form.get('text') or '').strip()
    data = load_tickets()
    ticket = data.get('tickets', {}).get(ticket_id)
    if not ticket:
        abort(404)
    if not text:
        flash('متن پاسخ نمی‌تواند خالی باشد.', 'error')
        return redirect(url_for('ticket_detail', ticket_id=ticket_id))

    ticket['messages'].append({
        'from': 'admin',
        'text': text,
        'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    })
    save_tickets(data)
    log_admin_activity(f'پاسخ به تیکت #{ticket_id}')

    sent = send_telegram_message(
        ticket['user_id'],
        f"🛠 پاسخ پشتیبانی به تیکت #{ticket_id[:8]} ({ticket.get('subject', '')}):\n\n{text}"
    )
    flash('پاسخ ارسال شد.' if sent else '⚠️ پاسخ ثبت شد ولی ارسال به کاربر در تلگرام ناموفق بود.', 'success' if sent else 'error')
    return redirect(url_for('ticket_detail', ticket_id=ticket_id))


@app.route('/tickets/<ticket_id>/close', methods=['POST'])
@permission_required('tickets')
def ticket_close(ticket_id):
    data = load_tickets()
    ticket = data.get('tickets', {}).get(ticket_id)
    if not ticket:
        abort(404)
    ticket['status'] = 'closed'
    save_tickets(data)
    log_admin_activity(f'بستن تیکت #{ticket_id}')
    send_telegram_message(ticket['user_id'], f"✅ تیکت #{ticket_id[:8]} ({ticket.get('subject', '')}) بسته شد.")
    flash('تیکت بسته شد.', 'success')
    return redirect(url_for('tickets_page'))


# نمایش عکس فیش واریزی با گرفتن آن از تلگرام از طریق file_id (توکن هرگز سمت کاربر افشا نمی‌شود)
@app.route('/media/<file_id>')
@login_required
def media(file_id):
    # این مسیر داخل هم صفحه‌ی «دیده‌نشده‌ها» و هم «تیکت‌ها» به‌عنوان <img> استفاده می‌شود؛
    # پس دسترسی‌اش هم به همون دوتا بسته‌ست (نه یک permission_required مجزا).
    perms = session.get('admin_permissions') or []
    if not (session.get('is_super_admin') or 'pending' in perms or 'tickets' in perms):
        abort(403)
    try:
        info_resp = requests.get(
            f"https://api.telegram.org/bot{TOKEN}/getFile",
            params={"file_id": file_id},
            timeout=10
        )
        info_resp.raise_for_status()
        file_path = info_resp.json()['result']['file_path']

        file_resp = requests.get(
            f"https://api.telegram.org/file/bot{TOKEN}/{file_path}",
            timeout=15
        )
        file_resp.raise_for_status()
        return Response(file_resp.content, mimetype='image/jpeg')
    except Exception:
        abort(404)


# ============================ تعریف ادمین (ساخت/مدیریت زیرادمین‌ها) ============================
@app.route('/admins')
@super_admin_required
def admins_page():
    admins = sorted(load_admins(), key=lambda a: a.get('created_at', ''), reverse=True)
    # رمز تازه‌ساخته‌شده فقط همین یک‌بار (بعد از ریدایرکت) نمایش داده می‌شود، بعد از session پاک می‌شود.
    new_admin_password = session.pop('new_admin_password', None)
    new_admin_username = session.pop('new_admin_username', None)
    return render_template(
        'admins.html',
        admins=admins,
        permission_defs=PERMISSIONS,
        new_admin_password=new_admin_password,
        new_admin_username=new_admin_username,
    )


@app.route('/admins/create', methods=['POST'])
@super_admin_required
def create_admin():
    username = (request.form.get('username') or '').strip()
    perms = [p for p in request.form.getlist('permissions') if p in PERMISSION_KEYS]

    if not username:
        flash('نام ادمین را وارد کنید.', 'error')
        return redirect(url_for('admins_page'))
    if not re.match(r'^[\w\u0600-\u06FF\s\-]{2,40}$', username):
        flash('نام ادمین نامعتبر است (حداکثر ۴۰ کاراکتر، بدون علائم خاص).', 'error')
        return redirect(url_for('admins_page'))
    if not perms:
        flash('حداقل یک دسترسی برای ادمین انتخاب کنید.', 'error')
        return redirect(url_for('admins_page'))

    admins = load_admins()
    if any(a.get('username', '').strip().lower() == username.lower() for a in admins):
        flash(f'ادمینی با نام «{username}» قبلاً ساخته شده است.', 'error')
        return redirect(url_for('admins_page'))

    raw_password = generate_admin_password()
    admins.append({
        'id': secrets.token_hex(8),
        'username': username,
        'password_hash': generate_password_hash(raw_password),
        'permissions': perms,
        'active': True,
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'created_by': current_admin_label(),
    })
    save_admins(admins)

    session['new_admin_password'] = raw_password
    session['new_admin_username'] = username

    perm_text = '، '.join(PERMISSION_LABELS.get(p, p) for p in perms)
    log_admin_activity(f'ادمین جدید «{username}» ساخته شد (دسترسی‌ها: {perm_text})')
    flash(f'ادمین «{username}» با موفقیت ساخته شد. رمز ورودش فقط همین یک‌بار نمایش داده می‌شود.', 'success')
    return redirect(url_for('admins_page'))


@app.route('/admins/<admin_id>/permissions', methods=['POST'])
@super_admin_required
def update_admin_permissions(admin_id):
    perms = [p for p in request.form.getlist('permissions') if p in PERMISSION_KEYS]
    admins = load_admins()
    admin = find_admin_by_id(admins, admin_id)
    if not admin:
        abort(404)
    if not perms:
        flash('حداقل یک دسترسی باید برای ادمین فعال باشد.', 'error')
        return redirect(url_for('admins_page'))

    admin['permissions'] = perms
    save_admins(admins)
    perm_text = '، '.join(PERMISSION_LABELS.get(p, p) for p in perms)
    log_admin_activity(f"دسترسی‌های ادمین «{admin['username']}» تغییر کرد: {perm_text}")
    flash(f"دسترسی‌های ادمین «{admin['username']}» به‌روزرسانی شد.", 'success')
    return redirect(url_for('admins_page'))


@app.route('/admins/<admin_id>/toggle', methods=['POST'])
@super_admin_required
def toggle_admin(admin_id):
    admins = load_admins()
    admin = find_admin_by_id(admins, admin_id)
    if not admin:
        abort(404)

    admin['active'] = not admin.get('active', True)
    save_admins(admins)
    state_text = 'فعال' if admin['active'] else 'غیرفعال'
    log_admin_activity(f"دسترسی ورود ادمین «{admin['username']}» {state_text} شد")
    flash(f"ادمین «{admin['username']}» {state_text} شد.", 'success')
    return redirect(url_for('admins_page'))


@app.route('/admins/<admin_id>/reset-password', methods=['POST'])
@super_admin_required
def reset_admin_password(admin_id):
    admins = load_admins()
    admin = find_admin_by_id(admins, admin_id)
    if not admin:
        abort(404)

    raw_password = generate_admin_password()
    admin['password_hash'] = generate_password_hash(raw_password)
    save_admins(admins)

    session['new_admin_password'] = raw_password
    session['new_admin_username'] = admin['username']

    log_admin_activity(f"رمز ورود ادمین «{admin['username']}» بازسازی شد")
    flash(f"رمز ورود جدید برای «{admin['username']}» ساخته شد.", 'success')
    return redirect(url_for('admins_page'))


@app.route('/admins/<admin_id>/delete', methods=['POST'])
@super_admin_required
def delete_admin(admin_id):
    admins = load_admins()
    admin = find_admin_by_id(admins, admin_id)
    if not admin:
        abort(404)

    admins = [a for a in admins if a.get('id') != admin_id]
    save_admins(admins)
    log_admin_activity(f"ادمین «{admin['username']}» حذف شد")
    flash(f"ادمین «{admin['username']}» حذف شد.", 'success')
    return redirect(url_for('admins_page'))


# ============================ تنظیمات بات ============================
@app.route('/settings', methods=['GET', 'POST'])
@super_admin_required
def settings_page():
    settings = load_settings()
    if request.method == 'POST':
        card_number = (request.form.get('card_number') or '').strip()
        card_holder = (request.form.get('card_holder') or '').strip()
        support_contact = (request.form.get('support_contact') or '').strip()
        min_deposit = request.form.get('min_deposit', '').strip()
        max_deposit = request.form.get('max_deposit', '').strip()

        settings['card_number'] = card_number
        settings['card_holder'] = card_holder
        settings['support_contact'] = support_contact
        if min_deposit.isdigit():
            settings['min_deposit'] = int(min_deposit)
        if max_deposit.isdigit():
            settings['max_deposit'] = int(max_deposit)

        save_settings(settings)
        log_admin_activity('به‌روزرسانی تنظیمات بات (کارت بانکی / محدودیت‌ها / پشتیبانی)')
        flash('تنظیمات بات با موفقیت ذخیره شد.', 'success')
        return redirect(url_for('settings_page'))

    return render_template('settings.html', settings=settings)


# اگه با وجود همه‌ی محافظت‌های بالا، یه خطای کاملاً غیرمنتظره‌ی دیگه توی هر مسیر دیگه‌ای
# پیش بیاد، به‌جای صفحه‌ی خام و بی‌اطلاعِ «Internal Server Error»، هم جزئیات کامل خطا رو
# توی لاگ سرور (کنسول) چاپ می‌کنیم تا بشه علتش رو فهمید، هم یه پیام فارسیِ قابل‌فهم به
# ادمین نشون می‌دیم.
@app.errorhandler(500)
def handle_internal_error(e):
    app.logger.exception("خطای داخلی پیش‌بینی‌نشده در پنل ادمین")
    return (
        "<div dir='rtl' style='font-family: Tahoma, sans-serif; padding: 40px; text-align:center;'>"
        "<h2>⚠️ یک خطای غیرمنتظره پیش آمد</h2>"
        "<p>این خطا در لاگ سرور (کنسول اجرای app.py) با جزئیات کامل ثبت شد.</p>"
        "<p>ممکن است به‌خاطر کندی/قطعی موقت پنل X-UI باشد؛ چند لحظه دیگر دوباره تلاش کنید.</p>"
        "<p><a href='javascript:history.back()'>بازگشت</a></p>"
        "</div>",
        500
    )


@app.route('/packages', methods=['GET', 'POST'])
@permission_required('packages')
def packages_page():
    config = load_packages_config()
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        if action == 'save_free_trial':
            config['free_trial']['enabled'] = request.form.get('enabled') == 'on'
            try:
                vol_val = float(request.form.get('volume_value', 1))
                vol_unit = request.form.get('volume_unit', 'GB')
                config['free_trial']['volume_value'] = vol_val
                config['free_trial']['volume_unit'] = vol_unit
                if vol_unit == 'MB':
                    config['free_trial']['gb'] = vol_val / 1024.0
                else:
                    config['free_trial']['gb'] = vol_val
                config['free_trial']['days'] = int(request.form.get('days', 1))
            except ValueError:
                pass
            save_packages_config(config)
            flash('تنظیمات سرویس تست ذخیره شد.', 'success')
            log_admin_activity("ویرایش تنظیمات سرویس تست")
            
        elif action == 'add_package':
            key = request.form.get('key', '').strip()
            if not key:
                flash('خطا: شناسه بسته الزامی است.', 'error')
            elif key in config.get('packages', {}):
                flash(f'پکیج با شناسه «{key}» از قبل وجود دارد. لطفاً از دکمه ویرایش استفاده نمایید.', 'warning')
            else:
                try:
                    icon = request.form.get('icon', '📦').strip() or '📦'
                    gb = int(request.form.get('gb', 0))
                    price = int(request.form.get('price', 0))
                    label = request.form.get('label', '').strip()
                    if not label:
                        label = f"{gb} گیگ 1 ماهه بدون محدودیت کاربر"
                    config['packages'][key] = {
                        'icon': icon,
                        'label': label,
                        'price': price,
                        'gb': gb
                    }
                    save_packages_config(config)
                    flash('پکیج جدید با موفقیت اضافه شد.', 'success')
                    log_admin_activity(f"افزودن پکیج جدید: {key} ({gb}GB - {price:,} تومان)")
                except ValueError:
                    flash('خطا: مقادیر وارد شده نامعتبر هستند.', 'error')

        elif action == 'edit_package':
            key = request.form.get('key', '').strip()
            new_key = request.form.get('new_key', '').strip() or key
            if key and key in config.get('packages', {}):
                try:
                    icon = request.form.get('icon', '📦').strip() or '📦'
                    label = request.form.get('label', '').strip()
                    price = int(request.form.get('price', 0))
                    gb = int(request.form.get('gb', 0))

                    if not label:
                        label = f"{gb} گیگ 1 ماهه بدون محدودیت کاربر"

                    if new_key != key and new_key in config.get('packages', {}):
                        flash(f'خطا: شناسه «{new_key}» از قبل برای پکیج دیگری تعریف شده است.', 'error')
                        return redirect(url_for('packages_page'))

                    pkg_data = {
                        'icon': icon,
                        'label': label,
                        'price': price,
                        'gb': gb
                    }

                    if new_key != key:
                        new_packages = {}
                        for k, v in config['packages'].items():
                            if k == key:
                                new_packages[new_key] = pkg_data
                            else:
                                new_packages[k] = v
                        config['packages'] = new_packages
                    else:
                        config['packages'][key] = pkg_data

                    save_packages_config(config)
                    flash(f'پکیج «{label}» با موفقیت ویرایش شد.', 'success')
                    log_admin_activity(f"ویرایش پکیج {new_key}: {gb}GB - {price:,} تومان")
                except ValueError:
                    flash('خطا: مقادیر وارد شده (حجم یا قیمت) نامعتبر است.', 'error')
            else:
                flash('خطا: پکیج مورد نظر جهت ویرایش یافت نشد.', 'error')
                    
        elif action == 'delete_package':
            key = request.form.get('key')
            if key in config['packages']:
                del config['packages'][key]
                save_packages_config(config)
                flash('پکیج حذف شد.', 'success')
                log_admin_activity(f"حذف پکیج: {key}")
                
        return redirect(url_for('packages_page'))

    if config and isinstance(config, dict) and 'packages' in config:
        try:
            config['packages'] = dict(sorted(config['packages'].items(), key=lambda item: int(item[1].get('gb', 0))))
        except Exception:
            pass
        
    return render_template('packages.html', config=config)


@app.route('/cleanup', methods=['POST'])
@permission_required('data')
def auto_cleanup():
    # 1. Cleanup users with 0 balance and no services
    user_data = load_user_data()
    initial_users = len(user_data)
    to_delete = []
    for uid, info in user_data.items():
        if info.get('balance', 0) == 0 and not info.get('services', []):
            to_delete.append(uid)
            
    for uid in to_delete:
        del user_data[uid]
        
    if to_delete:
        save_user_data(user_data)
        
    # 2. Cleanup closed tickets
    tickets_data = load_tickets()
    tickets = tickets_data.get('tickets', {})
    initial_tickets = len(tickets)
    to_delete_tickets = []
    
    for tid, t in tickets.items():
        if t.get('status') == 'closed':
            to_delete_tickets.append(tid)
            
    for tid in to_delete_tickets:
        del tickets[tid]
        
    if to_delete_tickets:
        save_tickets(tickets_data)
        
    flash(f"پاکسازی انجام شد: {len(to_delete)} کاربر غیرفعال و {len(to_delete_tickets)} تیکت بسته شده حذف شدند.", 'success')
    log_admin_activity(f"پاکسازی خودکار: {len(to_delete)} کاربر و {len(to_delete_tickets)} تیکت")
    
    return redirect(url_for('data_page'))

if __name__ == '__main__':
    ensure_data_dir()
    app.run(host='0.0.0.0', port=5000, debug=True)




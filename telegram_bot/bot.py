import telebot
from telebot import types
import random
import os
import json
import uuid
import requests
import time
import io
from urllib.parse import urlparse
from datetime import datetime

try:
    import qrcode
    from PIL import Image  # noqa: F401  (فقط برای این‌که مطمئن بشیم واقعاً نصبه)
    QRCODE_AVAILABLE = True
except ImportError:
    # اگه qrcode یا Pillow نصب نباشن (طبق requirements.txt باید باشن)، به‌جای کرش کل
    # ربات موقع استارت، فقط دکمه‌ی «دریافت QRCODE» یک پیام خطای واضح می‌ده.
    QRCODE_AVAILABLE = False


TOKEN = '8809838645:AAF-Z8l271aFwVoXiFr2a-IPgFbCAOZati8'
bot = telebot.TeleBot(TOKEN, num_threads=25)

# نشونه‌ی نسخه، فقط برای اینکه بشه سریع مطمئن شد پروسه‌ای که الان روی سرور اجرا شده
# واقعاً همین فایل جدیده، نه یک نسخه‌ی قدیمی که هنوز زنده مونده.
BOT_CODE_VERSION = "2026-07-08-v5-rename-on-panel-all-raw-links-pillow-fix"
print(f"[bot.py] در حال اجرا با نسخه‌ی کد: {BOT_CODE_VERSION}")

# کاراکتر نامرئی برای اصلاح جهت نمایش اعداد داخل متن فارسی (جلوگیری از چسبیدن به چپ)
RLM = '\u200f'

def rtl_num(value):
    """عدد/شناسه را طوری برمی‌گرداند که تلگرام آن را به چپ نچسباند و به اشتباه لینک شماره تلفن نسازد."""
    return f"{RLM}{value}{RLM}"

#=====================مسیر فایل‌های داده (مشترک بین ربات و پنل ادمین)==================
# هر دو پروژه (ربات و سایت پنل) باید دقیقاً به یک پوشه‌ی data بخونن/بنویسن.
# پیش‌فرض: یک پوشه‌ی "data" کنار پوشه‌ی project (یعنی هم‌سطح با telegram_bot و admin_panel)
# — این مسیر بر اساس محل خودِ فایل bot.py محاسبه می‌شود، نه محل اجرای دستور،
# پس فرقی نمی‌کند از کجا اسکریپت را اجرا کنی، همیشه یک پوشه‌ی یکسان استفاده می‌شود.
# اگر خواستی مسیر دیگری (مثلاً روی یک دیسک/سرور جدا) تعیین کنی، متغیر محیطی
# ZEROTRACE_DATA_DIR را ست کن — فقط حتماً دقیقاً همین مقدار را برای پنل ادمین هم ست کن.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get('ZEROTRACE_DATA_DIR') or os.path.join(_PROJECT_ROOT, 'data')
USER_DATA_FILE = os.path.join(DATA_DIR, 'user_data.txt')
PENDING_DEPOSITS_FILE = os.path.join(DATA_DIR, 'pending_deposits.json')

def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)

#=====================بسته‌های اشتراک==================
PACKAGES = {
    '25gb': {'icon': '📦', 'label': '25 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 90000, 'gb': 25},
    '50gb': {'icon': '📦', 'label': '50 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 175000, 'gb': 50},
    '75gb': {'icon': '🚀', 'label': '75 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 265000, 'gb': 75},
    '100gb': {'icon': '🚀', 'label': '100 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 320000, 'gb': 100},
}

#=====================اتصال به پنل X-UI (فقط API Token - بدون کوکی/سشن)==================
# احراز هویت کاملاً بر پایه API Token پنل 3x-ui است (Settings → Security → API Token).
# هیچ لاگین یوزرنیم/پسورد و هیچ کوکی/سشنی استفاده نمی‌شود.
# ⚠️ توکن زیر یک‌بار به‌صورت متن ساده در چت فرستاده شد؛ توصیه می‌شود از پنل
# (Settings → Security → API Token) یک توکن جدید بسازی، همین یکی را غیرفعال/حذف کنی،
# و توکن جدید را از طریق متغیر محیطی XUI_API_TOKEN ست کنی (به‌جای هاردکد کردن در کد).
XUI_BASE_URL = os.environ.get('XUI_BASE_URL', 'https://shop.afrashopesfahan.ir:8080/5QC8oRqYd1XSAk7yet').rstrip('/')
XUI_API_TOKEN = os.environ.get('XUI_API_TOKEN', 'FPaM2cwJvFKVoo35vwnBAKB5tj1R8HFnQRDzwvOaRSCPctBv')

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
    """اسمی که کاربر برای سرویسش انتخاب کرده رو برای استفاده در شناسه‌ی کلاینت پنل آماده می‌کنه:
    فاصله‌های تکراری رو جمع می‌کنه و طولش رو محدود می‌کنه تا هم روی پنل تمیز دیده بشه
    و هم به مشکلی برنخوریم (طول خیلی زیاد و ...)."""
    cleaned = " ".join((name or "").strip().split())
    return cleaned[:30] if cleaned else "کاربر"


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

def save_user_id(user_id, user_data):
    ensure_data_dir()
    with open(USER_DATA_FILE, "w", encoding="utf-8") as file:
        for uid, uinfo in user_data.items():
            file.write(f"{uid}:{json.dumps(uinfo, ensure_ascii=False)}\n")

def load_user_data():
    user_data = {}
    if os.path.exists(USER_DATA_FILE):
        with open(USER_DATA_FILE, "r", encoding="utf-8") as file:
            for line in file:
                line = line.strip()
                if not line:
                    continue
                uid, uinfo = line.split(":", 1)
                parsed = None
                try:
                    parsed = json.loads(uinfo)
                except json.JSONDecodeError:
                    parsed = None

                if isinstance(parsed, dict):
                    # فرمت جدید: یک دیکشنری کامل
                    user_data[uid] = parsed
                else:
                    # فرمت قدیمی: فقط عدد موجودی (یا هر مقدار غیر دیکشنری دیگر)
                    try:
                        balance_value = int(parsed) if parsed is not None else int(uinfo)
                    except (ValueError, TypeError):
                        balance_value = 0
                    user_data[uid] = {"balance": balance_value, "services": []}
    return user_data

def ensure_user(user_data, user_id):
    """اگر کاربر وجود نداشت می‌سازدش و در هر حالت اطلاعات کاربر را برمی‌گرداند."""
    if user_id not in user_data:
        user_data[user_id] = {"balance": 0, "services": []}
    else:
        # اطمینان از وجود کلیدهای لازم
        user_data[user_id].setdefault("balance", 0)
        user_data[user_id].setdefault("services", [])
    return user_data[user_id]

def get_user_balance(user_id):
    user_data = load_user_data()
    info = user_data.get(user_id)
    return int(info.get("balance", 0)) if info else 0

def get_user_services(user_id):
    user_data = load_user_data()
    info = user_data.get(user_id)
    return info.get("services", []) if info else []

#=====================لیست «دیده نشده‌ها» (فیش‌های واریزی ثبت شده)==================
def load_pending_deposits():
    ensure_data_dir()
    if os.path.exists(PENDING_DEPOSITS_FILE):
        try:
            with open(PENDING_DEPOSITS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (json.JSONDecodeError, ValueError):
            return []
    return []

def save_pending_deposits(deposits):
    ensure_data_dir()
    with open(PENDING_DEPOSITS_FILE, "w", encoding="utf-8") as f:
        json.dump(deposits, f, ensure_ascii=False, indent=2)

def add_pending_deposit(user_id, amount, file_id):
    """هر فیش واریزی که کاربر ارسال می‌کند اینجا ثبت می‌شود تا در پنل ادمین
    زیر بخش «دیده نشده‌ها» قابل مشاهده و رسیدگی باشد، حتی اگر ادمین آن را در تلگرام فراموش کند."""
    deposits = load_pending_deposits()
    deposits.append({
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "amount": amount,
        "file_id": file_id,
        "created_at": datetime.now().strftime('%Y-%m-%d %H:%M'),
        "status": "pending"  # pending / approved / rejected
    })
    save_pending_deposits(deposits)

#=====================شناسه عددی==================
@bot.callback_query_handler(func=lambda call: call.data == 'send_fish')
def handle_new_button_callback(call):
    bot.send_message(call.message.chat.id, "🔍 مبلغ واریز شده از طریق کارت به کارت را به تومان وارد نمائید.\n‼️ مثال : 200000\n\n⁉️ مبلغ پرداختی را مانند مثال بالا ارسال کنید و بدون نوشتن هیچ گونه موارد اضافی! (مبالغ رو  حتما به تومان وارد کنید نه به ریال)\n\n⚠️ درصورتی که فیش واریزی شما با مبلغ وارد شده مطابقت نداشته باشید توسط بخش حساب داری حتما رد خواهد شد و شارژ حساب کاربری مدت زمان بیشتری طول خواهد کشید.")

    bot.register_next_step_handler(call.message, process_user_input)

def process_user_input(message):
    user_input = message.text

    if user_input is not None and user_input.isdigit():
        amount = int(user_input)

        bot.send_message(message.chat.id, "🔍 لطفا عکس فیش واریزی خود را جهت بررسی ارسال نمائید.")
        bot.register_next_step_handler(message, process_user_image, amount)
    else:
        bot.send_message(message.chat.id, "❌ ورودی نامعتبر است. لطفاً یک عدد معتبر وارد کنید.")
        bot.register_next_step_handler(message, process_user_input)


def process_user_image(message, amount):
    if message.photo:
        photo = message.photo[-1].file_id

        admin_chat_id = 8843306369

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
        bot.send_message(message.chat.id, "❌ لطفا یک عکس از فیش واریزی ارسال کنید.")
        bot.register_next_step_handler(message, process_user_image, amount)

#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
#==============================admin_field=======================================

ADMIN_PASSWORD = '2233'

@bot.message_handler(commands=['admin'])
def admin_command(message):
    bot.send_message(message.chat.id, 'لطفا رمز را وارد کنید:')
    bot.register_next_step_handler(message, process_admin_password)

def process_admin_password(message):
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

#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
#==================بازیابی سرویس‌های یتیم (Timeout در بازیابیِ bulkCreate)=========
# اگر bulkCreate روی پنل واقعاً موفق شده باشه ولی به‌خاطر Timeout در پاسخ HTTP در
# دیتای ربات ثبت نشده باشه، ادمین (فقط از چت خودش) می‌تونه با این دستور پیداش کنه
# و خرید رو تکمیل کنه:
#   /recover <user_id> [package_key]
# اگه package_key رو ندی، بر اساس حجم واقعیِ ساخته‌شده روی پنل نزدیک‌ترین بسته
# حدس زده می‌شه.

ADMIN_CHAT_ID = 8843306369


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
    bot.send_message(message.chat.id, 'لطفاً شناسه عددی شخص مورد نظر را وارد کنید:')
    bot.register_next_step_handler(message, process_member_id)

def process_member_id(message):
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
            f'آیدی کاربر "{rtl_num(member_id)}" یافت شد.\n💰 موجودی کنونی: {balance} تومان\n📦 سرویس‌های فعال: {services_count} عدد',
            reply_markup=markup
        )
    else:
        bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

@bot.callback_query_handler(func=lambda call: call.data == 'set_discount')
def handle_set_discount(call):
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, "🎟 لطفاً کد تخفیف مورد نظر خود را ارسال کنید.")
    bot.register_next_step_handler(call.message, process_discount_code)

def process_discount_code(message):
    code = message.text.strip() if message.text else ""
    if code:
        # اینجا می‌توانید منطق اعتبارسنجی و ذخیره کد تخفیف را اضافه کنید
        bot.send_message(message.chat.id, f"✅ کد تخفیف «{code}» دریافت شد و در حال بررسی است.")
    else:
        bot.send_message(message.chat.id, "❌ کد تخفیف نامعتبر است. لطفاً دوباره تلاش کنید.")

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

    if balance < price:
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"❌ موجودی کیف پول شما کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {price:,} تومان\n\n💸 لطفاً از بخش «افزایش موجودی 💸» ابتدا حساب خود را شارژ نمائید."
        )
        return

    bot.answer_callback_query(call.id)

    confirm_markup = types.InlineKeyboardMarkup(row_width=2)
    confirm_markup.add(
        types.InlineKeyboardButton('✅ بله', callback_data=f'confirm_buy:{package_key}'),
        types.InlineKeyboardButton('❌ خیر', callback_data='cancel_buy'),
    )
    bot.send_message(
        call.message.chat.id,
        f"📦 بسته: {package['label']}\n💳 قیمت: {price:,} تومان\n\n❓ آیا از خرید این بسته مطمئن هستید؟",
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

    if balance < price:
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"❌ موجودی کیف پول شما دیگر کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {price:,} تومان"
        )
        return

    bot.answer_callback_query(call.id)
    # پیام «آیا مطمئن هستید» رو حذف می‌کنیم تا کاربر نتونه دوباره روی «بله»/«خیر» بزنه.
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(
        call.message.chat.id,
        "✏️ لطفاً یک اسم برای این سرویس ارسال کنید (مثلاً «گوشی من» یا «لپ‌تاپ»).\n"
        "این اسم فقط برای خودتان است تا سرویس‌هایتان را در «اشتراک های من» راحت‌تر تشخیص دهید."
    )
    bot.register_next_step_handler(call.message, process_service_name, package_key, user_id)


def process_service_name(message, package_key, user_id):
    service_name = message.text.strip() if message.text else ""

    if not service_name:
        bot.send_message(message.chat.id, "❌ اسم نامعتبر است. لطفاً یک اسم برای سرویس ارسال کنید.")
        bot.register_next_step_handler(message, process_service_name, package_key, user_id)
        return

    package = PACKAGES.get(package_key)
    if not package:
        bot.send_message(message.chat.id, "❌ بسته مورد نظر دیگر در دسترس نیست.")
        return

    # موجودی را دوباره چک می‌کنیم چون ممکنه بین مرحله‌ی تایید و رسیدن اسم، موجودی تغییر کرده باشه
    user_data = load_user_data()
    info = ensure_user(user_data, user_id)
    balance = int(info.get('balance', 0))
    price = package['price']

    if balance < price:
        bot.send_message(
            message.chat.id,
            f"❌ موجودی کیف پول شما دیگر کافی نیست.\n\n💰 موجودی فعلی شما: {balance:,} تومان\n💳 قیمت این بسته: {price:,} تومان"
        )
        return

    bot.send_message(message.chat.id, "⏳")

    sub_id = uuid.uuid4().hex[:16]
    # اسمی که روی پنل (فیلد email/بولک) دیده می‌شه: اسم دلخواه کاربر + آیدی عددی خودش
    # (مثلاً «گوشی من-8357529225») تا هم قابل تشخیص باشه هم یکتاییش تضمین‌تر بشه.
    # آیدی عددی جدا هم توی فیلد comment همون کلاینت ذخیره می‌شه (برای شناسایی دقیق
    # توسط /recover و پیگیری‌های ادمین روی خودِ پنل).
    xui_email = _build_xui_email(service_name, user_id)

    # نکته‌ی مهم: عمداً موجودی رو قبل از موفقیت ساخت سرویس کم نمی‌کنیم،
    # تا اگه ارتباط با پنل قطع بود یا خطا داد، کاربر بابت سرویسی که ساخته نشده پول نده.
    try:
        # xui_create_service ممکنه اگه این اسم قبلاً روی پنل (توسط یه کاربر دیگه) گرفته
        # شده باشه، خودکار یه پسوند کوتاه اضافه کنه؛ برای همین ایمیل نهایی رو از خروجی
        # خودش می‌گیریم، نه از چیزی که فرستادیم.
        xui_email = xui_create_service(xui_email, sub_id, package['gb'], expiry_days=30, comment=str(user_id))
    except XUIError as e:
        # حتی وقتی این درخواست خطا می‌دهد (مثلاً Timeout)، ممکن است خودِ bulkCreate
        # روی پنل موفق شده باشد؛ قبل از اعلام شکست قطعی، وجود واقعی کلاینتِ همین
        # تلاش (با همین ایمیل) را روی پنل چک می‌کنیم تا کاربر بی‌خودی سرویسش را
        # از دست ندهد و بابت چیزی که ساخته شده، دوباره معطل/سردرگم نشود.
        recovered = xui_client_exists(xui_email)

        if not recovered:
            bot.send_message(
                message.chat.id,
                "❌ متأسفانه در حال حاضر امکان ساخت سرویس روی سرور وجود ندارد.\n"
                "هیچ مبلغی از حساب شما کسر نشده. لطفاً کمی بعد دوباره تلاش کنید یا با پشتیبانی تماس بگیرید."
            )
            try:
                bot.send_message(
                    8843306369,
                    f"⚠️ خطا در ساخت سرویس روی پنل X-UI برای کاربر {user_id}:\n{str(e)}"
                )
            except Exception:
                pass
            return

        # سرویس در واقع روی پنل ساخته شده بود (فقط پاسخ HTTP دیر رسیده)؛ مسیر عادی موفقیت را ادامه می‌دهیم.
        try:
            bot.send_message(
                8843306369,
                f"ℹ️ برای کاربر {user_id} قبلاً Timeout گزارش شده بود، ولی سرویس روی پنل واقعاً ساخته شده بود؛ "
                "به‌صورت خودکار بازیابی و برای کاربر ارسال شد."
            )
        except Exception:
            pass

    # این تماس معمولاً سریعه چون تنظیمات Subscription پنل کش شده‌ست (فقط بار اول واقعاً
    # از پنل گرفته می‌شه، و اون بار اول هم الان چند بار retry داره). اگه با این حال خطا
    # داد، سرویس رو (که واقعاً روی پنل ساخته شده) از دست نمی‌دیم؛ به‌عنوان روش پشتیبان،
    # تک‌تک لینک‌های واقعی (نه یک لینک سابسکریپشن واحد) رو مستقیماً از پنل می‌گیریم.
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
                8843306369,
                f"⚠️ سرویس کاربر {user_id} (ایمیل {xui_email}) روی پنل ساخته شد ولی گرفتن لینک "
                f"سابسکریپشن یکپارچه خطا داد:\n{str(e)}\n\n"
                f"روش پشتیبان (subLinks): {'موفق، ' + str(len(raw_links)) + ' کانفیگ پیدا شد و برای کاربر فرستاده شد' if raw_links else 'این هم چیزی برنگردوند'}"
            )
        except Exception:
            pass

    new_balance = balance - price
    info['balance'] = new_balance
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

    if sub_link and not sub_link_is_raw:
        bot.send_message(
            message.chat.id,
            f"✅ سرویس «{service_name}» با موفقیت فعال شد!\n\n"
            f"📦 حجم: {package['gb']} گیگ (یک ماهه)\n"
            f"💸 مبلغ کسر شده: {price:,} تومان\n"
            f"💹 موجودی جدید: {new_balance:,} تومان\n\n"
            f"🔗 لینک سابسکریپشن شما:\n{sub_link}\n\n"
            "این لینک را در اپلیکیشن وی‌پی‌ان خودتان (مثلاً v2rayNG، Hiddify، NekoRay) به‌عنوان Subscription اضافه کنید.\n\n"
            "هر موقع خواستید، از بخش «اشتراک های من 📱» می‌تونید حجم و زمان باقی‌مونده رو ببینید."
        )
    elif sub_link and sub_link_is_raw:
        bot.send_message(
            message.chat.id,
            f"✅ سرویس «{service_name}» با موفقیت فعال شد!\n\n"
            f"📦 حجم: {package['gb']} گیگ (یک ماهه)\n"
            f"💸 مبلغ کسر شده: {price:,} تومان\n"
            f"💹 موجودی جدید: {new_balance:,} تومان\n\n"
            "⚠️ ساخت لینک سابسکریپشنِ یکپارچه موقتاً با خطا مواجه شد، برای همین به‌جاش کانفیگ‌های "
            f"جداگانه‌ی همین سرویس رو می‌فرستم (هر کدوم رو باید دستی توی اپلیکیشن اضافه کنید):\n\n{sub_link}\n\n"
            "بعداً از بخش «اشتراک های من 📱» دوباره امتحان می‌کنیم لینک یکپارچه رو بسازیم."
        )
    else:
        bot.send_message(
            message.chat.id,
            f"✅ سرویس «{service_name}» با موفقیت روی سرور فعال شد!\n\n"
            f"📦 حجم: {package['gb']} گیگ (یک ماهه)\n"
            f"💸 مبلغ کسر شده: {price:,} تومان\n"
            f"💹 موجودی جدید: {new_balance:,} تومان\n\n"
            "⚠️ فقط ساخت لینک سابسکریپشن با یک خطای موقت مواجه شد؛ به زودی برایتان ارسال می‌شود "
            "یا می‌توانید از پشتیبانی بخواهید."
        )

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


def _service_card_markup(sub_id, back_only=False):
    markup = types.InlineKeyboardMarkup(row_width=2)
    if back_only:
        markup.add(types.InlineKeyboardButton("↩️ بازگشت", callback_data="svc_back"))
        return markup
    markup.add(types.InlineKeyboardButton("🔄 تمدید سرویس", callback_data=f"svc_renew:{sub_id}"))
    markup.add(
        types.InlineKeyboardButton("🔳 دریافت QRCODE", callback_data=f"svc_qr:{sub_id}"),
        types.InlineKeyboardButton("🔗 دریافت لینک تکی", callback_data=f"svc_raw:{sub_id}"),
    )
    markup.add(types.InlineKeyboardButton("✏️ تغییر اسم سرویس", callback_data=f"svc_rename:{sub_id}"))
    markup.add(types.InlineKeyboardButton("↩️ بازگشت", callback_data="svc_back"))
    return markup


def _build_service_card_text(name, total_gb, status, sub_link, link_label, from_cache=False, checked_at=None):
    used_str = _format_data_size(status['used_bytes'])
    jalali_date, remaining_text = _format_expiry(status.get('expiry_ms'))
    is_expired = remaining_text == "منقضی شده ❌"
    is_active = bool(status.get('enabled', True)) and not is_expired
    status_dot = "🟢" if is_active else "🔴"
    status_text = "فعال" if is_active else ("منقضی شده" if is_expired else "غیرفعال")
    expiry_line = f"{jalali_date} ( {remaining_text} )" if jalali_date else remaining_text

    lines = [
        f"📛 اسم سرویس : {name}",
        "",
        f"📦 حجم سرویس : {total_gb} گیگابایت",
        f"📥 حجم مصرفی : {used_str}",
        "",
        f"⏱ وضعیت سرویس : {status_text} {status_dot}",
        "",
        f"⏳ تاریخ انقضا : {expiry_line}",
        "",
        "🔗 لینک اتصال :",
        sub_link,
    ]
    if from_cache:
        lines += ["", f"⚠️ پنل الان کند/در دسترس نیست؛ اطلاعات بالا مربوط به آخرین بررسیِ موفق است ({checked_at})."]
    lines += ["", "یکی از گزینه‌های زیر را انتخاب کنید 👇"]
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
                text, chat_id=loading_msg.chat.id, message_id=loading_msg.message_id, reply_markup=markup
            )
        except Exception:
            bot.send_message(call.message.chat.id, text, reply_markup=markup)

    if (not sub_link or sub_link_is_raw) and service.get('sub_id'):
        # سرویس‌های قدیمی که موقع خرید لینکشون ذخیره نشده بود، یا سرویس‌هایی که فقط
        # کانفیگ‌های خام (fallback) داشتن: همین الان یک بار دیگه امتحان می‌کنیم لینک
        # سابسکریپشن یکپارچه‌ی واقعی رو بسازیم؛ اگه بازم نشد، همون کانفیگ‌های خام رو نگه می‌داریم.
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
        sub_link = "⚠️ لینک هنوز آماده نشده — با پشتیبانی تماس بگیرید."

    if not xui_email:
        # سرویس قدیمی که اصلاً به پنل X-UI وصل نبوده
        _finish(
            f"🔹 {name}\n📅 تاریخ فعال‌سازی: {service.get('date', '-')}",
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
                8843306369,
                f"⚠️ خطا در گرفتن وضعیت سرویس (ایمیل {xui_email}) برای کاربر {user_id}:\n{e}"
            )
        except Exception:
            pass

    if status is None:
        # پنل الان جواب نداد. اگه از یک بار قبلی که موفق شده بودیم مقدار کش‌شده داریم،
        # همون رو با یک برچسبِ روشن نشون می‌دیم؛ این‌جوری کاربر همیشه یه عدد می‌بینه.
        cached = service.get('last_status')
        if cached:
            text = _build_service_card_text(
                name, total_gb, cached, sub_link, link_label,
                from_cache=True, checked_at=cached.get('checked_at', '-')
            )
        else:
            text = (
                f"🔹 {name}\n"
                f"📦 حجم سرویس: {total_gb} گیگابایت\n\n"
                "⚠️ در حال حاضر امکان بررسی وضعیت این سرویس نیست، لطفاً کمی بعد دوباره امتحان کنید.\n\n"
                f"🔗 {link_label} شما (این همیشه معتبره، حتی وقتی وضعیت لحظه‌ای در دسترس نیست):\n{sub_link}"
            )
        _finish(text, markup=_service_card_markup(sub_id))
        return

    # وضعیتِ همین لحظه رو کش می‌کنیم تا دفعه‌ی بعد اگه پنل جواب نداد، به‌جای هیچی
    # نشون دادن، آخرین وضعیتِ واقعاً موفق رو نشون بدیم.
    service['last_status'] = dict(status, checked_at=datetime.now().strftime('%Y-%m-%d %H:%M'))
    user_data[user_id] = info
    save_user_id(user_id, user_data)

    text = _build_service_card_text(name, total_gb, status, sub_link, link_label)
    _finish(text, markup=_service_card_markup(sub_id))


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
        text = f"❌ تغییر اسم روی پنل X-UI ناموفق بود: {e}\nاسم سرویس تغییر نکرد."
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
        f"✅ اسم سرویس به «{new_name}» تغییر کرد (هم توی ربات، هم روی پنل X-UI).\n\n"
        "⚠️ توجه: به‌خاطر نحوه‌ی کار خودِ پنل X-UI، شمارنده‌ی «حجم مصرفی» این سرویس بعد از "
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
            "این سرویس قدیمی به پنل وصل نیست و قابل تمدید خودکار نیست؛ لطفاً با پشتیبانی تماس بگیرید.",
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
            bot.edit_message_text(
                f"❌ تمدید سرویس ناموفق بود؛ هیچ مبلغی کسر نشد.\nجزئیات: {e}",
                chat_id=loading_msg.chat.id, message_id=loading_msg.message_id
            )
        except Exception:
            bot.send_message(call.message.chat.id, f"❌ تمدید سرویس ناموفق بود؛ هیچ مبلغی کسر نشد.\nجزئیات: {e}")
        return

    new_balance = balance - price
    info['balance'] = new_balance
    service['gb'] = package['gb']
    service['package_label'] = package['label']
    # کش وضعیت قبلی دیگه معتبر نیست چون حجم/تاریخ انقضا عوض شده.
    service.pop('last_status', None)
    user_data[user_id] = info
    save_user_id(user_id, user_data)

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


@bot.callback_query_handler(func=lambda call: True)
def handle_callback_query(call):
    try:
        # این هندلرها با هندلرهای اختصاصی خودشان مدیریت می‌شوند
        if (call.data in ('send_fish', 'set_discount', 'cancel_buy', 'cancel_renew')
                or call.data.startswith('buy_package:')
                or call.data.startswith('confirm_buy:')
                or call.data.startswith('confirm_renew:')
                or call.data.startswith('svc:')
                or call.data.startswith('svc_')):
            return

        callback_data = call.data.split(':')
        action = callback_data[0]

        if len(callback_data) < 2:
            return

        member_id = callback_data[1]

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
        print(f"Error handling callback query: {e}")


def set_custom_balance(message, member_id):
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

            bot.send_message(
                message.chat.id,
                f'افزایش موجودی برای "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance}'
            )
            try:
                bot.send_message(
                    member_id,
                    f'🌹اطلاعیه\n\n🎊 تراکنش کارت به کارت شما توسط ادمین تایید شد.\n💸 مبلغ {increase_amount} تومان به حساب شما اضافه شد.\n💹موجودی جدید شما : {new_balance} تومان \n\n✅ اکنون می توانید از بخش خرید اشتراک اقدام به تهیه سرویس نمائید.'
                )
            except Exception:
                pass
        else:
            bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

    except ValueError:
        bot.send_message(message.chat.id, 'لطفاً یک مبلغ معتبر وارد کنید.')


def withdraw_amount(message, member_id):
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
                    message.chat.id, f'برداشت از حساب "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance}'
                )
                try:
                    bot.send_message(
                        member_id,
                        f'⚠اطلاعیه⚠\n\nکاربر گرامی🌹\n💸مبلغ {withdrawal_amount} تومان از حساب شما کسر گردید\n\n💹موجودی جدید شما {new_balance} تومان .'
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


#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
#================================================================================
@bot.message_handler(commands=['start'])
def start(message):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)

    buy_service = types.KeyboardButton('خرید اشتراک 🛒')
    my_account = types.KeyboardButton('حساب من 👤')
    my_subscriptions = types.KeyboardButton('اشتراک های من 📱')
    Inventory_ncrease = types.KeyboardButton('افزایش موجودی 💸')
    Support = types.KeyboardButton('پشتیبانی 📞')

    markup.add(buy_service, my_account, my_subscriptions, Inventory_ncrease, Support)

    bot.send_message(
        message.chat.id,
        "سلام {0.first_name} عزیز 👋\nبه ربات رسمی **ZeroTrace VPN** خوش آمدید ✨\n\n🔒 **امنیت، سرعت و دسترسی بدون محدودیت**\nبا ZeroTrace بدون برجا گذاشتن هیچ ردپایی به اینترنت آزاد متصل شوید.\n\n──────────────────\n❗️ **توجه بسیار مهم:**\n🔹 خدمات و پشتیبانی ما کاملاً از طریق همین ربات ارائه می‌شود. با اطمینان کامل از این ربات استفاده کنید.\n👈 از هیچ ربات یا آیدی دیگری به جز این ربات برای خرید استفاده نکنید.\n\n⚠️ **هشدار درباره تبلیغات تلگرام:**\nپیام‌هایی که با عنوان «Ad» یا «تبلیغ» در بالای این ربات نمایش داده می‌شوند، توسط خود پلتفرم تلگرام قرار می‌گیرند و هیچ ارتباطی با مجموعه ما ندارند. لطفاً جهت حفظ امنیت خود از کلیک روی آن‌ها خودداری نمایید.\n──────────────────\n\n🔻 برای ادامه، لطفاً یکی از گزینه‌های زیر را انتخاب کنید ⚜".format(message.from_user),
        reply_markup=markup
    )
#================================================================================
#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////


@bot.message_handler(content_types=['text'])
def bot_message(message):
    if message.chat.type == 'private':

        if message.text == 'بازگشت به صفحه اصلی ⚜':
            start(message)


        elif message.text == 'پشتیبانی 📞':
            bot.send_message(message.chat.id, "📞 پشتیبانی\n\nبرای ارتباط سریع‌تر با تیم پشتیبانی، از طریق آیدی زیر با ما در تماس باشید 👇\n\n🆔 @ZeroTrace_Admin\n\n✉️ سؤال، پیشنهاد، مشکل یا انتقاد خود را در قالب یک پیام متنی کامل و یکجا برای ما ارسال کنید.\n\n⏱ تیم پشتیبانی در سریع‌ترین زمان ممکن پاسخگوی شما خواهد بود.")


        elif message.text == 'افزایش موجودی 💸':

            keyboard = types.InlineKeyboardMarkup(row_width=1)
            button = types.InlineKeyboardButton("ارسال فیش واریزی 📝", callback_data='send_fish')
            keyboard.add(button)
            bot.send_message(message.chat.id, "سلام {0.first_name} عزیز 👋\n\nلطفا مبلغ دلخواه خود را ( حداقل 10,000 تومان ) و ( حداکثر 1,000,000 تومان ) را به شماره کارت زیر واریز نمائید.\n\n👤 نام صاحب حساب : آزاده خوشبین ساروکلایی\n\n💳 شماره کارت جهت واریز : 6219861917761149\n\n⛔️ ارسال هرگونه رسید جعلی یا مبالغ فیشینگی باعث مسدود شدن به صورت دائم در ربات خواهید شد.\n\n✅ بعد واریز وجه لطفا از طریق دکمه (📝 ارسال فیش واریزی) اقدام به ثبت تراکنش خود نمائید.".format(message.from_user), reply_markup=keyboard)

        elif message.text == 'خرید اشتراک 🛒':
            user_id = str(message.from_user.id)
            user_data = load_user_data()
            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)
            balance = int(info.get('balance', 0))

            text = (
                "⚡️ خرید اشتراک ZeroTrace VPN\n\n"
                "• پرسرعت و متصل به اینترنت ملی\n"
                "• سرعت و پایداری بیشتر\n"
                "• دور زدن فیلترینگ و تحریم پلتفرم‌ها\n"
                "• بدون محدودیت تعداد کاربر\n"
                "• پشتیبانی آنلاین ۲۴ ساعته + گارانتی\n\n"
                f"💰 موجودی فعلی شما: {balance:,} تومان\n\n"
                "⬇️ حجم اشتراک را انتخاب کنید:"
            )

            markup = types.InlineKeyboardMarkup(row_width=1)
            for key, pkg in PACKAGES.items():
                btn_text = f"{pkg['icon']} {pkg['label']} - {pkg['price']:,} تومان"
                markup.add(types.InlineKeyboardButton(btn_text, callback_data=f'buy_package:{key}'))

            bot.send_message(message.chat.id, text, reply_markup=markup)

        elif message.text == 'حساب من 👤':
            user_data = load_user_data()

            user_id = str(message.from_user.id)

            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)

            balance = int(info.get('balance', 0))
            services = info.get('services', [])
            active_services_count = len(services)

            username = f"@{message.from_user.username}" if message.from_user.username else "ثبت نشده"

            account_info = (
                "حساب کاربری 🪪\n\n"
                f"📝 نام کاربری: <code>{username}</code>\n"
                f"🔢 آیدی عددی: <code>{user_id}</code>\n"
                f"📦 سرویس‌های فعال: {active_services_count} عدد\n"
                f"💰 موجودی کیف پول: {balance} تومان\n\n"
                "✂️ برای افزایش موجودی از دکمهٔ زیر استفاده کنید.\n\n"
            )

            markup = types.InlineKeyboardMarkup(row_width=1)
            discount_button = types.InlineKeyboardButton('🎟 تنظیم کد تخفیف', callback_data='set_discount')
            charge_button = types.InlineKeyboardButton('💸 شارژ کیف پول (افزایش موجودی)', callback_data='send_fish')
            markup.add(discount_button, charge_button)

            bot.send_message(message.chat.id, account_info, reply_markup=markup, parse_mode='HTML')

        elif message.text == 'اشتراک های من 📱':
            try:
                text, markup = _build_my_services_view(str(message.from_user.id))
                bot.send_message(message.chat.id, text, reply_markup=markup)
            except Exception as e:
                # هر اتفاق غیرمنتظره‌ای که بیفته، حداقل یک پیام به کاربر می‌رسه به‌جای سکوت کامل
                try:
                    bot.send_message(
                        message.chat.id,
                        "⚠️ در حال حاضر امکان نمایش اشتراک‌های شما نیست. لطفاً کمی بعد دوباره امتحان کنید."
                    )
                except Exception:
                    pass
                try:
                    bot.send_message(8843306369, f"⚠️ خطا در «اشتراک های من» برای کاربر {message.from_user.id}:\n{e}")
                except Exception:
                    pass




#================================================================================
#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////

if __name__ == '__main__':
    bot.polling(none_stop=True)

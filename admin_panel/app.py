import os
import json
from functools import wraps
from datetime import datetime, timedelta

import requests
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, Response, abort
)

# ============================ تنظیمات ============================
# توکن باید دقیقاً همان توکن ربات تلگرام باشد (bot.py) تا پیام‌های تایید/رد
# برای کاربر ارسال شوند و عکس فیش‌ها قابل نمایش باشند.
# پیشنهاد می‌شود در استفاده‌ی واقعی/سرور، این مقادیر را به‌جای هاردکد،
# از متغیرهای محیطی (Environment Variables) بخوانید.
TOKEN = os.environ.get('ZEROTRACE_BOT_TOKEN', '8809838645:AAF-Z8l271aFwVoXiFr2a-IPgFbCAOZati8')
ADMIN_PASSWORD = os.environ.get('ZEROTRACE_ADMIN_PASSWORD', '2233')
SECRET_KEY = os.environ.get('ZEROTRACE_SECRET_KEY', 'zerotrace-panel-secret-key-change-me')

# اتصال به پنل X-UI (دقیقاً همون تنظیمات bot.py) — لازمه تا وقتی از پنل ادمین
# سرویس یک کاربر حذف می‌شه، همون کلاینت واقعاً از روی پنل X-UI هم پاک بشه؛
# وگرنه فقط از رکوردهای محلی (JSON) حذف می‌شد ولی سرویس همچنان روی پنل و برای
# کاربر فعال می‌موند.
XUI_BASE_URL = os.environ.get('XUI_BASE_URL', 'https://shop.afrashopesfahan.ir:8080/5QC8oRqYd1XSAk7yet').rstrip('/')
XUI_API_TOKEN = os.environ.get('XUI_API_TOKEN', 'FPaM2cwJvFKVoo35vwnBAKB5tj1R8HFnQRDzwvOaRSCPctBv')

# باید دقیقاً همان پوشه‌ی دیتای ربات باشد. پیش‌فرض: پوشه‌ی "data" کنار پوشه‌ی project
# (هم‌سطح با telegram_bot و admin_panel) — بر اساس محل خودِ فایل app.py محاسبه می‌شود،
# نه محل اجرای دستور، پس فرقی نمی‌کند از کجا اجراش کنی.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get('ZEROTRACE_DATA_DIR') or os.path.join(_PROJECT_ROOT, 'data')
USER_DATA_FILE = os.path.join(DATA_DIR, 'user_data.txt')
PENDING_DEPOSITS_FILE = os.path.join(DATA_DIR, 'pending_deposits.json')

app = Flask(__name__)
app.secret_key = SECRET_KEY


# ============================ توابع داده (سازگار با bot.py) ============================
def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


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
                    user_data[uid] = parsed
                else:
                    try:
                        balance_value = int(parsed) if parsed is not None else int(uinfo)
                    except (ValueError, TypeError):
                        balance_value = 0
                    user_data[uid] = {"balance": balance_value, "services": []}
    return user_data


def save_user_data(user_data):
    ensure_data_dir()
    with open(USER_DATA_FILE, "w", encoding="utf-8") as file:
        for uid, uinfo in user_data.items():
            file.write(f"{uid}:{json.dumps(uinfo, ensure_ascii=False)}\n")


def ensure_user(user_data, user_id):
    if user_id not in user_data:
        user_data[user_id] = {"balance": 0, "services": []}
    else:
        user_data[user_id].setdefault("balance", 0)
        user_data[user_id].setdefault("services", [])
    return user_data[user_id]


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


def xui_get_client_traffic(email):
    """وضعیت لحظه‌ای یک کلاینت (حجم مصرفی/انقضا) رو از پنل X-UI می‌گیرد.
    اگه چیزی نگرفت یا پنل در دسترس نبود، None برمی‌گردونه (خطا رو بالا نمی‌ندازه) تا
    صفحه‌ی مدیریت کاربر همیشه لود بشه، حتی وقتی پنل موقتاً قطع/کند است."""
    if not email:
        return None
    url = f"{XUI_BASE_URL}/panel/api/clients/traffic/{email}"
    try:
        resp = _xui_session.get(url, timeout=8)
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


def build_service_view(service):
    """برای یک سرویس، اطلاعات نمایشی کامل (زمان ثبت، زمان پایان، حجم کل/مصرفی/باقیمانده،
    وضعیت) رو آماده می‌کند. اول سعی می‌کند وضعیت لحظه‌ای رو مستقیم از پنل X-UI بگیرد؛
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
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper


@app.context_processor
def inject_globals():
    pending_count = 0
    if session.get('logged_in'):
        deposits = load_pending_deposits()
        pending_count = len([d for d in deposits if d.get('status') == 'pending'])
    return {'nav_pending_count': pending_count}


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        password = request.form.get('password', '')
        if password == ADMIN_PASSWORD:
            session['logged_in'] = True
            return redirect(url_for('dashboard'))
        flash('رمز عبور اشتباه است.', 'error')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# ============================ داشبورد ============================
@app.route('/')
@login_required
def dashboard():
    user_data = load_user_data()
    deposits = load_pending_deposits()
    pending_count = len([d for d in deposits if d.get('status') == 'pending'])
    total_balance = sum(int(v.get('balance', 0)) for v in user_data.values())
    total_services = sum(len(v.get('services', [])) for v in user_data.values())

    return render_template(
        'dashboard.html',
        users_count=len(user_data),
        pending_count=pending_count,
        total_balance=total_balance,
        total_services=total_services,
    )


# ============================ اعضا ============================
@app.route('/members')
@login_required
def members_list():
    query = request.args.get('q', '').strip()
    user_data = load_user_data()

    items = []
    for uid, info in user_data.items():
        if query and query not in uid:
            continue
        items.append({
            'id': uid,
            'balance': int(info.get('balance', 0)),
            'services_count': len(info.get('services', [])),
        })

    items.sort(key=lambda x: x['balance'], reverse=True)
    return render_template('members.html', members=items, query=query)


@app.route('/members/<user_id>')
@login_required
def member_detail(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)
    info = user_data[user_id]

    # برای هر سرویس، اطلاعات کامل‌تر (زمان ثبت/پایان، حجم مصرفی و...) رو کنارش آماده می‌کنیم.
    services_view = []
    for service in info.get('services', []):
        services_view.append({'service': service, 'view': build_service_view(service)})

    return render_template('member_detail.html', user_id=user_id, info=info, services_view=services_view)


@app.route('/members/<user_id>/increase', methods=['POST'])
@login_required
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
@login_required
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
@login_required
def zero_balance(user_id):
    user_data = load_user_data()
    if user_id not in user_data:
        abort(404)

    info = user_data[user_id]
    info['balance'] = 0
    user_data[user_id] = info
    save_user_data(user_data)

    send_telegram_message(user_id, '⚠اطلاعیه⚠\n\n💀موجودی شما توسط ادمین صفر شد.')
    flash('موجودی حساب صفر شد.', 'success')
    return redirect(url_for('member_detail', user_id=user_id))


@app.route('/members/<user_id>/remove-service/<int:index>', methods=['POST'])
@login_required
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
@login_required
def pending_list():
    deposits = load_pending_deposits()
    pending_only = [d for d in deposits if d.get('status') == 'pending']
    pending_only.sort(key=lambda d: d.get('created_at', ''))
    return render_template('pending.html', deposits=pending_only)


@app.route('/pending/<deposit_id>/approve', methods=['POST'])
@login_required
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
@login_required
def reject_pending(deposit_id):
    deposits = load_pending_deposits()
    target = next((d for d in deposits if d.get('id') == deposit_id), None)
    if not target:
        flash('این درخواست یافت نشد.', 'error')
        return redirect(url_for('pending_list'))

    target['status'] = 'rejected'
    save_pending_deposits(deposits)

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


# نمایش عکس فیش واریزی با گرفتن آن از تلگرام از طریق file_id (توکن هرگز سمت کاربر افشا نمی‌شود)
@app.route('/media/<file_id>')
@login_required
def media(file_id):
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


if __name__ == '__main__':
    ensure_data_dir()
    app.run(host='0.0.0.0', port=5000, debug=True)

import telebot
from telebot import types
import random
import os
import json
import uuid
from datetime import datetime


TOKEN = '8809838645:AAF-Z8l271aFwVoXiFr2a-IPgFbCAOZati8'
bot = telebot.TeleBot(TOKEN)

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
    '25gb': {'icon': '📦', 'label': '25 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 90000},
    '50gb': {'icon': '📦', 'label': '50 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 175000},
    '75gb': {'icon': '🚀', 'label': '75 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 265000},
    '100gb': {'icon': '🚀', 'label': '100 گیگ 1 ماهه بدون محدودیت کاربر', 'price': 320000},
}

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

    new_balance = balance - price
    info['balance'] = new_balance
    info.setdefault('services', [])
    info['services'].append({
        'name': package['label'],
        'date': datetime.now().strftime('%Y-%m-%d %H:%M')
    })
    user_data[user_id] = info
    save_user_id(user_id, user_data)

    bot.answer_callback_query(call.id, text='✅ خرید با موفقیت انجام شد!')
    bot.send_message(
        call.message.chat.id,
        f"✅ خرید شما با موفقیت انجام شد!\n\n📦 سرویس: {package['label']}\n💸 مبلغ کسر شده: {price:,} تومان\n💹 موجودی جدید: {new_balance:,} تومان\n\nمی‌توانید از بخش «اشتراک های من 📱» جزئیات آن را مشاهده کنید."
    )

@bot.callback_query_handler(func=lambda call: True)
def handle_callback_query(call):
    try:
        # این هندلرها با هندلرهای اختصاصی خودشان مدیریت می‌شوند
        if call.data in ('send_fish', 'set_discount') or call.data.startswith('buy_package:'):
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
                bot.answer_callback_query(call.id, text=f"سرویس «{removed.get('name', 'سرویس')}» حذف شد.")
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
            user_data = load_user_data()

            user_id = str(message.from_user.id)

            info = ensure_user(user_data, user_id)
            save_user_id(user_id, user_data)

            services = info.get('services', [])

            if not services:
                text = (
                    "📱 اشتراک های من\n\n"
                    "❌ شما در حال حاضر هیچ اشتراک فعالی ندارید.\n\n"
                    "🛒 برای تهیه سرویس از دکمه «خرید اشتراک 🛒» استفاده کنید."
                )
            else:
                lines = [
                    "📱 اشتراک های من\n",
                    f"📦 تعداد سرویس‌های فعال: {len(services)} عدد\n"
                ]
                for idx, service in enumerate(services, start=1):
                    name = service.get('name', 'سرویس نامشخص')
                    date = service.get('date', '-')
                    lines.append(f"{idx}. 🔹 {name}\n   📅 تاریخ فعال‌سازی: {date}")
                text = "\n".join(lines)

            bot.send_message(message.chat.id, text)


#================================================================================
#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////

bot.polling(none_stop=True)

import telebot
from telebot import types
import random
import os



TOKEN = '8809838645:AAF-Z8l271aFwVoXiFr2a-IPgFbCAOZati8'
bot = telebot.TeleBot(TOKEN)

#=====================شناسه عددی==================
def generate_user_id(length=8):
    return ''.join([random.choice('0123456789') for _ in range(length)])

def save_user_id(user_id, user_data):
    with open("data\\user_data.txt", "w") as file:
        for user_id, user_info in user_data.items():
            file.write(f"{user_id}:{user_info}\n")

def load_user_data():
    user_data = {}
    if os.path.exists("data\\user_data.txt"):
        with open("data\\user_data.txt", "r") as file:
            for line in file:
                user_id, user_info = line.strip().split(":", 1)
                user_data[user_id] = int(user_info)
    else:
        user_data = {}

    return user_data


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

        if user_id not in user_data:
            user_data[user_id] = generate_user_id()
            save_user_id(user_id, user_data)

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

#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
#==============================admin_field=======================================

def get_user_balance(user_id):
    user_data = load_user_data()
    return int(user_data.get(user_id, 0))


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
        user_info = user_data[member_id]
        balance = int(user_info)

        markup = types.InlineKeyboardMarkup()
        increase_balance_button = types.InlineKeyboardButton('افزایش موجودی', callback_data=f'increase_balance:{member_id}')
        withdraw_button = types.InlineKeyboardButton('برداشت از حساب', callback_data=f'withdraw:{member_id}')
        ban_user = types.InlineKeyboardButton('صفر کردن حساب', callback_data=f'ban_user:{member_id}')

        markup.add(increase_balance_button, withdraw_button, ban_user)

        bot.send_message(
            message.chat.id,
            f'آیدی کاربر "{member_id}" یافت شد. موجودی کنونی: {balance} تومان',
            reply_markup=markup
        )
    else:
        bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

@bot.callback_query_handler(func=lambda call: True)
def handle_callback_query(call):
    try:
        callback_data = call.data.split(':')
        action = callback_data[0]
        member_id = callback_data[1]

        user_data = load_user_data()

        if member_id in user_data:
            user_info = user_data[member_id]
            balance = int(user_info)

            if action == 'increase_balance':
                bot.send_message(call.message.chat.id, f'لطفاً موجودی جدید برای "{member_id}" را وارد کنید:')
                bot.register_next_step_handler(call.message, lambda msg: set_custom_balance(msg, member_id))
            elif action == 'withdraw':
                bot.send_message(call.message.chat.id, f'لطفاً مبلغ برداشت از حساب "{member_id}" را وارد کنید:')
                bot.register_next_step_handler(call.message, lambda msg: withdraw_amount(msg, member_id))
            elif action == 'ban_user':
                user_data[member_id] = '0'
                save_user_id(member_id, user_data)
                bot.answer_callback_query(call.id, text=f'موجودی حساب "{member_id}" با موفقیت صفر شد!')

                bot.send_message(
                member_id,
                f'⚠اطلاعیه⚠\n\n💀موجودی شما توسط ادمین صفر شد.'
            )
            save_user_id(member_id, user_data)
        else:
            bot.answer_callback_query(call.id, text=f'آیدی کاربر "{member_id}" یافت نشد.')

    except Exception as e:
        print(f"Error handling callback query: {e}")


def set_custom_balance(message, member_id):
    try:
        increase_amount = int(message.text.strip())

        user_data = load_user_data()

        if member_id in user_data:
            user_info = user_data[member_id]
            balance = int(user_info)

            new_balance = balance + increase_amount
            user_data[member_id] = str(new_balance)
            save_user_id(member_id, user_data)

            # افزودن یک به تعداد سرویس‌های فعال و پرداخت‌های موفق
            user_data['active_services'] = user_data.get('active_services', 0) + 1
            user_data['successful_payments'] = user_data.get('successful_payments', 0) + 1
            save_user_id(member_id, user_data)

            bot.send_message(
                message.chat.id,
                f'افزایش موجودی برای "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance}'
            )
            bot.send_message(
                member_id,
                f'🌹اطلاعیه\n\n🎊 تراکنش کارت به کارت شما توسط ادمین تایید شد.\n💸 مبلغ {increase_amount} تومان به حساب شما اضافه شد.\n💹موجودی جدید شما : {new_balance} تومان \n\n✅ اکنون می توانید از بخش خرید اشتراک اقدام به تهیه سرویس نمائید.'
            )
        else:
            bot.send_message(message.chat.id, f'آیدی کاربر "{member_id}" یافت نشد.')

    except ValueError:
        bot.send_message(message.chat.id, 'لطفاً یک مبلغ معتبر وارد کنید.')


def withdraw_amount(message, member_id):
    try:
        withdrawal_amount = int(message.text.strip())

        user_data = load_user_data()

        if member_id in user_data:
            user_info = user_data[member_id]
            balance = int(user_info)

            if withdrawal_amount <= balance:
                new_balance = balance - withdrawal_amount
                user_data[member_id] = str(new_balance)
                save_user_id(member_id, user_data)
                bot.send_message(
                    message.chat.id, f'برداشت از حساب "{member_id}" با موفقیت انجام شد! موجودی جدید: {new_balance}'
                )
                bot.send_message(
                    member_id,
                    f'⚠اطلاعیه⚠\n\nکاربر گرامی🌹\n💸مبلغ {withdrawal_amount} تومان از حساب شما کسر گردید\n\n💹موجودی جدید شما {new_balance} تومان .'
                )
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
    Inventory_ncrease = types.KeyboardButton('افزایش موجودی 💸')
    try_use = types.KeyboardButton('آموزش اتصال 🕹')
    Support = types.KeyboardButton('پشتیبانی 📞')

    markup.add(buy_service, my_account, Inventory_ncrease, try_use, Support)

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

        elif message.text == 'حساب من 👤':
            user_data = load_user_data()

            user_id = str(message.from_user.id)

            if user_id not in user_data:
                user_data[user_id] = 0
                save_user_id(user_id, user_data)

            balance = get_user_balance(user_id)

            account_info = f'👤شناسه کاربری : {user_id}\n 🏦 موجودی حساب : {balance} تومان\n\n🟢سرویس های فعال : {user_data.get("active_services", 0)}\n✅پرداخت های موفق : {user_data.get("successful_payments", 0)}'

            bot.send_message(message.chat.id, account_info)


#================================================================================
#////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////

bot.polling(none_stop=True)
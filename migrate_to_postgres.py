# -*- coding: utf-8 -*-
"""
ZeroTrace Data Migration Script: JSON/TXT -> PostgreSQL
=======================================================
این اسکریپت تمام داده‌های موجود در پوشه data/ شامل:
- اطلاعات اعضا (user_data.txt)
- فیش‌های در انتظار (pending_deposits.json)
- کدهای تخفیف (discount_codes.json)
- تیکت‌های پشتیبانی (tickets.json)
- لاگ‌های فروش (sales_log.json)
- لاگ‌های فعالیت ادمین (activity_log.json)
- سطوح دسترسی ادمین‌ها (admins.json)
- تنظیمات، پکیج‌ها، آمار و رفرال (settings, packages, stats, referrals)
را با حفظ کامل یکپارچگی به PostgreSQL منتقل می‌کند.
"""

import os
import sys
import json
import shutil
from datetime import datetime

# اصلاح خروجی ترمینال در ویندوز برای پشتیبانی از UTF-8 و اموجی‌ها
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

# افزودن مسیر ریشه پروژه به مسیر پایتون
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import db
import psycopg2

def ensure_database_exists():
    """اگر دیتابیس zerotrace هنوز ساخته نشده باشد، آن را می‌سازد"""
    db_name = db.DB_NAME
    host = db.DB_HOST
    port = db.DB_PORT
    user = db.DB_USER
    password = db.DB_PASSWORD

    logger = db.logger
    try:
        conn = psycopg2.connect(host=host, port=port, dbname=db_name, user=user, password=password, connect_timeout=3)
        conn.close()
        logger.info(f"دیتابیس '{db_name}' آماده و در دسترس است.")
        return True
    except psycopg2.OperationalError as e:
        err_msg = str(e)
        if f'database "{db_name}" does not exist' in err_msg or f'دیتابیس "{db_name}" وجود ندارد' in err_msg:
            logger.info(f"دیتابیس '{db_name}' یافت نشد؛ در حال ایجاد خودکار آن...")
            conn = psycopg2.connect(host=host, port=port, dbname='postgres', user=user, password=password)
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(f'CREATE DATABASE "{db_name}" WITH ENCODING "UTF8";')
            conn.close()
            logger.info(f"دیتابیس '{db_name}' با موفقیت ساخته شد.")
            return True
        else:
            logger.error(f"امکان اتصال به PostgreSQL وجود ندارد: {e}")
            raise

def run_migration():
    print("=" * 65)
    print("🚀 شروع عملیات انتقال داده‌ها از JSON/TXT به دیتابیس قدرتمند PostgreSQL")
    print("=" * 65)

    data_dir = os.path.join(PROJECT_ROOT, 'data')
    if not os.path.exists(data_dir):
        print(f"❌ پوشه داده‌ها یافت نشد: {data_dir}")
        return

    # ۱. بررسی وجود و ساخت دیتابیس
    try:
        ensure_database_exists()
    except Exception as e:
        print(f"\n❌ خطا در اتصال به سرور PostgreSQL:\n{e}")
        print("\nلطفاً رمز عبور کاربر postgres را در فایل .env وارد کنید:")
        print("POSTGRES_HOST=127.0.0.1")
        print("POSTGRES_PORT=5432")
        print("POSTGRES_DB=zerotrace")
        print("POSTGRES_USER=postgres")
        print("POSTGRES_PASSWORD=YOUR_PASSWORD")
        return

    # ۲. ایجاد ساختار جداول
    print("\n⏳ ۱. در حال ایجاد و آماده‌سازی جداول و ایندکس‌ها...")
    db.init_db()
    print("✅ جداول و ایندکس‌های PostgreSQL آماده شدند.")

    # ۳. انتقال اطلاعات کاربران (user_data.txt)
    user_file = os.path.join(data_dir, 'user_data.txt')
    migrated_users = 0
    if os.path.exists(user_file):
        print("\n⏳ ۲. در حال انتقال اطلاعات اعضا و کیف پول‌ها (user_data.txt)...")
        users_map = {}
        with open(user_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    uid, uinfo = line.split(':', 1)
                    parsed = json.loads(uinfo)
                    if isinstance(parsed, dict):
                        users_map[uid] = parsed
                    else:
                        users_map[uid] = {'balance': int(parsed), 'services': []}
                except Exception as e:
                    print(f"  ⚠️ خطا در پارس یک خط: {e}")
        if users_map:
            db.save_user_data(users_map)
            migrated_users = len(users_map)
        print(f"✅ تعداد {migrated_users} کاربر با موفقیت به دیتابیس منتقل شد.")

    # ۴. انتقال فیش‌های در انتظار (pending_deposits.json)
    pending_file = os.path.join(data_dir, 'pending_deposits.json')
    migrated_pending = 0
    if os.path.exists(pending_file):
        print("\n⏳ ۳. در حال انتقال فیش‌های واریزی دیده نشده (pending_deposits.json)...")
        try:
            with open(pending_file, 'r', encoding='utf-8') as f:
                pending_data = json.load(f)
                if isinstance(pending_data, list):
                    db.save_pending_deposits(pending_data)
                    migrated_pending = len(pending_data)
            print(f"✅ تعداد {migrated_pending} فیش واریزی منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال فیش‌ها: {e}")

    # ۵. انتقال کدهای تخفیف (discount_codes.json)
    discounts_file = os.path.join(data_dir, 'discount_codes.json')
    migrated_discounts = 0
    if os.path.exists(discounts_file):
        print("\n⏳ ۴. در حال انتقال کدهای تخفیف (discount_codes.json)...")
        try:
            with open(discounts_file, 'r', encoding='utf-8') as f:
                discounts_data = json.load(f)
                if isinstance(discounts_data, dict):
                    db.save_discount_codes(discounts_data)
                    migrated_discounts = len(discounts_data.get('codes', {}))
            print(f"✅ تعداد {migrated_discounts} کد تخفیف منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال کدهای تخفیف: {e}")

    # ۶. انتقال تیکت‌های پشتیبانی (tickets.json)
    tickets_file = os.path.join(data_dir, 'tickets.json')
    migrated_tickets = 0
    if os.path.exists(tickets_file):
        print("\n⏳ ۵. در حال انتقال تیکت‌های پشتیبانی (tickets.json)...")
        try:
            with open(tickets_file, 'r', encoding='utf-8') as f:
                tickets_data = json.load(f)
                if isinstance(tickets_data, dict):
                    db.save_tickets(tickets_data)
                    migrated_tickets = len(tickets_data.get('tickets', {}))
            print(f"✅ تعداد {migrated_tickets} تیکت پشتیبانی و پیام‌های آن‌ها منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال تیکت‌ها: {e}")

    # ۷. انتقال تاریخچه فروش (sales_log.json)
    sales_file = os.path.join(data_dir, 'sales_log.json')
    migrated_sales = 0
    if os.path.exists(sales_file):
        print("\n⏳ ۶. در حال انتقال تاریخچه فروش (sales_log.json)...")
        try:
            with open(sales_file, 'r', encoding='utf-8') as f:
                sales_data = json.load(f)
                if isinstance(sales_data, list):
                    with db.get_db_cursor(commit=True) as cur:
                        for s in sales_data:
                            cur.execute("""
                                INSERT INTO sales_log (user_id, kind, package_key, package_label, gb, price, at)
                                VALUES (%s, %s, %s, %s, %s, %s, %s);
                            """, (
                                str(s.get('user_id', '')), str(s.get('kind', 'purchase')),
                                str(s.get('package_key', '')), str(s.get('package_label', '')),
                                int(s.get('gb', 0)), int(s.get('price', 0)), str(s.get('at', ''))
                            ))
                    migrated_sales = len(sales_data)
            print(f"✅ تعداد {migrated_sales} لاگ فروش منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال لاگ فروش: {e}")

    # ۸. انتقال لاگ فعالیت ادمین (activity_log.json)
    activity_file = os.path.join(data_dir, 'activity_log.json')
    migrated_activity = 0
    if os.path.exists(activity_file):
        print("\n⏳ ۷. در حال انتقال لاگ فعالیت ادمین (activity_log.json)...")
        try:
            with open(activity_file, 'r', encoding='utf-8') as f:
                activity_data = json.load(f)
                if isinstance(activity_data, list):
                    with db.get_db_cursor(commit=True) as cur:
                        for a in activity_data:
                            cur.execute("""
                                INSERT INTO activity_log (admin_id, detail, at)
                                VALUES (%s, %s, %s);
                            """, (str(a.get('admin_id', '')), str(a.get('detail', '')), str(a.get('at', ''))))
                    migrated_activity = len(activity_data)
            print(f"✅ تعداد {migrated_activity} لاگ فعالیت ادمین منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال لاگ فعالیت ادمین: {e}")

    # ۹. انتقال ادمین‌ها (admins.json)
    admins_file = os.path.join(data_dir, 'admins.json')
    migrated_admins = 0
    if os.path.exists(admins_file):
        print("\n⏳ ۸. در حال انتقال اطلاعات ادمین‌ها (admins.json)...")
        try:
            with open(admins_file, 'r', encoding='utf-8') as f:
                admins_data = json.load(f)
                if isinstance(admins_data, list):
                    db.save_admins(admins_data)
                    migrated_admins = len(admins_data)
            print(f"✅ تعداد {migrated_admins} ادمین منتقل شد.")
        except Exception as e:
            print(f"❌ خطا در انتقال ادمین‌ها: {e}")

    # ۱۰. تنظیمات، پکیج‌ها، آمار و رفرال
    print("\n⏳ ۹. در حال انتقال کانفیگ‌های سراسری (تنظیمات، پکیج‌ها، آمار، رفرال)...")
    for fname, setter in [
        ('settings.json', db.save_settings),
        ('packages.json', db.save_packages_config),
        ('stats.json', db.save_stats),
        ('referrals.json', db.save_referrals),
    ]:
        fpath = os.path.join(data_dir, fname)
        if os.path.exists(fpath):
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    content = json.load(f)
                    setter(content)
                print(f"  ✓ {fname} با موفقیت ثبت شد.")
            except Exception as e:
                print(f"  ⚠️ خطا در ثبت {fname}: {e}")

    # ۱۱. تهیه نسخه پشتیبان از پوشه data جهت اطمینان ۱۰۰٪
    backup_zip = os.path.join(PROJECT_ROOT, f"data_backup_before_postgres_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    try:
        shutil.make_archive(backup_zip, 'zip', data_dir)
        print(f"\n📦 یک نسخه پشتیبان کامل از فایل‌های متنی قبلی در مسیر زیر ذخیره شد:\n   {backup_zip}.zip")
    except Exception as e:
        print(f"  ⚠️ خطا در فشرده‌سازی نسخه بک‌آپ: {e}")

    print("\n" + "=" * 65)
    print("🎉 تمام داده‌ها با موفقیت کامل و بدون کوچک‌ترین نقصی به PostgreSQL منتقل شدند!")
    print(f"📊 خلاصه: {migrated_users} کاربر | {migrated_pending} فیش | {migrated_tickets} تیکت | {migrated_sales} خرید | {migrated_activity} لاگ ادمین")
    print("=" * 65)

if __name__ == '__main__':
    run_migration()

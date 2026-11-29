# -*- coding: utf-8 -*-
"""
ZeroTrace Package Sync Script
=============================
این اسکریپت پکیج‌های جدید تعریف شده در data/packages.json را 
مستقیماً در جدول app_config دیتابیس PostgreSQL ثبت و ذخیره می‌کند.
"""

import os
import sys
import json

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import db

def main():
    pkg_path = os.path.join(PROJECT_ROOT, 'data', 'packages.json')
    if not os.path.exists(pkg_path):
        print(f"❌ خطا: فایل {pkg_path} یافت نشد.")
        return

    with open(pkg_path, 'r', encoding='utf-8') as f:
        config_data = json.load(f)

    pkgs = config_data.get('packages', {})
    print(f"📦 در حال بارگذاری {len(pkgs)} پکیج از فایل data/packages.json ...")
    for k, v in pkgs.items():
        print(f"   - {k}: {v.get('label')} | {v.get('gb')} گیگ | {v.get('price'):,} تومان")

    db.save_packages_config(config_data)
    print("\n✅ پکیج‌ها با موفقیت در دیتابیس PostgreSQL ثبت شدند!")
    print("🔄 اکنون تغییرات بلافاصله در پنل ادمین و ربات تلگرام قابل مشاهده است.")

if __name__ == '__main__':
    main()

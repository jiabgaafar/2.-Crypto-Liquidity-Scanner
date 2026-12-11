import os
import json
import time
import requests
import feedparser
from datetime import datetime
from deep_translator import GoogleTranslator

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "arabic_news_cache.json"

RSS_FEED_URL = "https://cointelegraph.com/rss"

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 CryptoNewsBot/4.0"})

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_cache(cache):
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS:
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    success = False
    for chat_id in CHAT_IDS:
        try:
            payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": False}
            res = session.post(url, json=payload, timeout=15)
            if res.status_code == 429:
                retry = res.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(retry)
                session.post(url, json=payload, timeout=15)
            success = True
        except Exception as e:
            print(f"فشل الإرسال إلى {chat_id}: {e}")
        time.sleep(1.5)
    return success

def main():
    print("📰 بدء بوت الأخبار (مصدر Cointelegraph + ترجمة)...")
    cache = load_cache()
    new_articles_sent = 0
    translator = GoogleTranslator(source='auto', target='ar')

    try:
        response = session.get(RSS_FEED_URL, timeout=15)
        if response.status_code != 200:
            print(f"❌ فشل الاتصال. كود الحالة: {response.status_code}")
            return

        feed = feedparser.parse(response.content)
        if not feed.entries:
            print("⚠️ لم يتم العثور على أخبار.")
            return

        print(f"✅ تم جلب {len(feed.entries)} خبراً. جاري الفحص...")

        # نأخذ 10 أخبار كحد أقصى
        for entry in feed.entries[:10]:
            title_en = entry.get("title", "").strip()
            link = entry.get("link", "").strip()

            if not title_en or not link or link in cache:
                continue

            try:
                # 🔴 إضافة تأخير لتجنب حظر جوجل
                time.sleep(1.5) 
                title_ar = translator.translate(title_en)
            except Exception as e:
                print(f"⚠️ فشل ترجمة خبر: {e}")
                title_ar = title_en # في حال فشل الترجمة، نرسل العنوان الأصلي

            msg = (
                f"📰 <b>{title_ar}</b>\n\n"
                f"📌 المصدر: Cointelegraph\n"
                f"🔗 <a href='{link}'>اقرأ الخبر كاملاً (بالإنجليزية)</a>"
            )
            if send_telegram(msg):
                cache[link] = datetime.utcnow().isoformat()
                new_articles_sent += 1
                time.sleep(2) # تأخير بين الرسائل

        if new_articles_sent > 0:
            save_cache(cache)
            print(f"🎉 تم إرسال {new_articles_sent} أخبار مترجمة.")
        else:
            print("ℹ️ لا توجد أخبار جديدة.")

    except Exception as e:
        print(f"❌ خطأ عام: {e}")

if __name__ == "__main__":
    main()

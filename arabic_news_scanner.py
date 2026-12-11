import os
import json
import time
import requests
import feedparser
from datetime import datetime

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "arabic_news_cache.json"

# 🔴 المصدر الجديد: أخبار Cointelegraph باللغة العربية عبر RSS
RSS_FEED_URL = "https://ar.cointelegraph.com/rss"

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ArabicCryptoNewsBot/2.0"})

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
    print("📰 بدء بوت الأخبار العربية (مصدر RSS)...")
    cache = load_cache()
    new_articles_sent = 0

    try:
        # جلب الأخبار من موجز RSS
        feed = feedparser.parse(RSS_FEED_URL)
        
        if not feed.entries:
            print("❌ فشل جلب الأخبار من الموجز. قد يكون الموقع تحت الصيانة.")
            return

        print(f"✅ تم جلب {len(feed.entries)} خبراً. جاري الفحص...")

        # نأخذ آخر 10 أخبار فقط لتجنب الإغراق
        for entry in feed.entries[:10]:
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            # استخراج المصدر
            source = "Cointelegraph Arabic"

            if not title or not link:
                continue

            if link not in cache:
                msg = (
                    f"📰 <b>{title}</b>\n\n"
                    f"📌 المصدر: {source}\n"
                    f"🔗 <a href='{link}'>اقرأ الخبر كاملاً</a>"
                )
                if send_telegram(msg):
                    cache[link] = datetime.utcnow().isoformat()
                    new_articles_sent += 1
                    time.sleep(2)

        if new_articles_sent > 0:
            save_cache(cache)
            print(f"✅ تم إرسال {new_articles_sent} أخبار جديدة.")
        else:
            print("ℹ️ لا توجد أخبار جديدة (تم إرسالها سابقاً).")

    except Exception as e:
        print(f"خطأ عام: {e}")

if __name__ == "__main__":
    main()

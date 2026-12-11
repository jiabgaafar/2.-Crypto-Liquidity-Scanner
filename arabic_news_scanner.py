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

# 🔴 المصدر الجديد: Investing.com (أخبار مالية عامة)
RSS_FEED_URL = "https://www.investing.com/rss/news_301.rss"

# 🔴 الكلمات المفتاحية لفلترة أخبار الكريبتو
CRYPTO_KEYWORDS = [
    "بيتكوين", "إيثيريوم", "عملة رقمية", "عملات رقمية", "كريبتو", "بلوكشين", 
    "bitcoin", "ethereum", "crypto", "blockchain", "binance", "coinbase"
]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ArabicCryptoNewsBot/3.0"})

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

def is_crypto_news(title):
    """التحقق مما إذا كان العنوان يحتوي على كلمات مفتاحية للكريبتو"""
    title_lower = title.lower()
    for kw in CRYPTO_KEYWORDS:
        if kw in title_lower:
            return True
    return False

def main():
    print("📰 بدء بوت الأخبار العربية (مصدر Investing.com)...")
    cache = load_cache()
    new_articles_sent = 0

    try:
        response = session.get(RSS_FEED_URL, timeout=15)
        if response.status_code != 200:
            print(f"❌ فشل الاتصال. كود الحالة: {response.status_code}")
            return

        feed = feedparser.parse(response.content)
        if not feed.entries:
            print("⚠️ لم يتم العثور على أخبار في الموجز.")
            return

        print(f"✅ تم جلب {len(feed.entries)} خبراً. جاري الفحص...")

        for entry in feed.entries[:20]: # نأخذ 20 خبراً لفلترتها
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            source = "Investing.com"

            if not title or not link:
                continue

            # فلترة الأخبار: فقط التي تحتوي على كلمات مفتاحية للكريبتو
            if not is_crypto_news(title):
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
            print(f"🎉 تم إرسال {new_articles_sent} أخبار جديدة.")
        else:
            print("ℹ️ لا توجد أخبار كريبتو جديدة (تم إرسالها سابقاً أو لا توجد حالياً).")

    except Exception as e:
        print(f"❌ خطأ عام: {e}")

if __name__ == "__main__":
    main()

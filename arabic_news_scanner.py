import os
import json
import time
import requests
from datetime import datetime

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "arabic_news_cache.json"

NEWS_API_URL = "https://cryptocurrency.cv/api/news"

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ArabicCryptoNewsBot/1.0"})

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

def fetch_news_with_retry(retries=3):
    """محاولة جلب الأخبار 3 مرات في حالة فشل السيرفر"""
    params = {"lang": "ar", "limit": 10}
    for attempt in range(retries):
        try:
            res = session.get(NEWS_API_URL, params=params, timeout=20)
            if res.status_code == 200:
                return res.json().get("articles", [])
            else:
                print(f"⚠️ محاولة {attempt + 1} فشلت. كود الحالة: {res.status_code}. جاري إعادة المحاولة بعد 5 ثوانٍ...")
                time.sleep(5)
        except Exception as e:
            print(f"⚠️ خطأ في الاتصال: {e}. جاري إعادة المحاولة...")
            time.sleep(5)
    return []

def main():
    print("📰 بدء بوت الأخبار العربية...")
    cache = load_cache()
    new_articles_sent = 0

    # جلب الأخبار باستخدام دالة إعادة المحاولة
    articles = fetch_news_with_retry()

    if not articles:
        print("❌ فشل جلب الأخبار من السيرفر بعد 3 محاولات. يبدو أن المنصة تحت الصيانة.")
        return

    print(f"✅ تم جلب {len(articles)} خبراً. جاري الفحص...")

    for article in articles:
        title = article.get("title", "").strip()
        link = article.get("link", "").strip()
        source = article.get("source", "مصدر غير معروف")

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

if __name__ == "__main__":
    main()

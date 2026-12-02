import os
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "spot_market_cache.json"

SPOT_BASES = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]

# ⚙️ إعدادات فحص السوق الكامل
MIN_24H_VOLUME = 1_000_000        # نفحص فقط العملات التي حجم تداولها اليومي أكبر من مليون دولار (لتجنب العملات الميتة)
MIN_LIVE_VOLUME = 20_000          # الحد الأدنى لسيولة الدقيقة الحالية (20 ألف دولار)
VOL_SPIKE_MULTIPLIER = 3.0        # يجب أن تكون السيولة الحالية 3 أضعاف المتوسط الطبيعي
COOLDOWN_SECONDS = 900            # منع تكرار نفس العملة لمدة 15 دقيقة

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 BinanceSpotWatcher/5.0"})

def spot_get(path: str, params: dict | None = None, timeout: int = 15) -> requests.Response:
    last_err = None
    for base in SPOT_BASES:
        try:
            res = session.get(f"{base}{path}", params=params, timeout=timeout)
            if res.status_code == 451 or res.status_code == 429:
                continue # تجاوز الحظر أو الخطأ وجرب الرابط الآخر
            res.raise_for_status()
            return res
        except Exception as e:
            last_err = e
            continue
    raise last_err if last_err else RuntimeError("تعذر الوصول لنطاقات السبوت")

def load_cache() -> dict:
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}

def save_cache(cache: dict) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: 
        print("⚠️ تحذير: BOT_TOKEN أو CHAT_ID غير مضبوط.")
        return False
    
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    success = False
    
    for chat_id in CHAT_IDS:
        try:
            payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}
            res = session.post(url, json=payload, timeout=15)
            res_json = res.json()
            
            if res_json.get("ok"):
                print(f"✅ تم إرسال التنبيه إلى: {chat_id}")
                success = True
            else:
                print(f"❌ فشل الإرسال إلى {chat_id}: {res_json.get('description')}")
            
            if res.status_code == 429:
                retry_after = res_json.get("parameters", {}).get("retry_after", 5)
                time.sleep(retry_after)
                session.post(url, json=payload, timeout=15)
                
        except Exception as e: 
            print(f"❌ خطأ في الاتصال لـ {chat_id}: {e}")
        
        time.sleep(1.5)
        
    return success

def fetch_all_spot_tickers() -> list[dict]:
    res = spot_get("/api/v3/ticker/24hr", timeout=20)
    raw = res.json()
    
    # جلب جميع العملات التي تتداول مقابل USDT
    usdt_pairs = [
        item for item in raw
        if isinstance(item, dict)
        and str(item.get("symbol", "")).endswith("USDT")
        and float(item.get("quoteVolume", 0.0) or 0.0) >= MIN_24H_VOLUME
    ]
    
    # ترتيبها حسب السيولة (الأعلى أولاً) - لكننا سنفحصها كلها
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0.0) or 0.0), reverse=True)
    return usdt_pairs

def check_live_spike(symbol: str) -> dict | None:
    try:
        # جلب 20 شمعة دقيقة (الدقيقة الأخيرة هي الحالية المفتوحة)
        res = spot_get("/api/v3/klines", params={"symbol": symbol, "interval": "1m", "limit": 20}, timeout=10)
        klines = res.json()
        if not klines or len(klines) < 20:
            return None
        
        current_candle = klines[-1]
        previous_candles = klines[:-1]
        
        live_vol = float(current_candle[7])
        
        if live_vol < MIN_LIVE_VOLUME:
            return None
            
        avg_vol = sum(float(c[7]) for c in previous_candles) / len(previous_candles)
        if avg_vol == 0: avg_vol = 1.0
        
        vol_mult = live_vol / avg_vol
        
        if vol_mult >= VOL_SPIKE_MULTIPLIER:
            buy_vol = float(current_candle[10])
            sell_vol = live_vol - buy_vol
            
            buy_pct = (buy_vol / live_vol) * 100
            sell_pct = 100 - buy_pct
            
            price = float(current_candle[4])
            open_price = float(current_candle[1])
            price_change = ((price - open_price) / open_price) * 100 if open_price > 0 else 0
            
            return {
                "symbol": symbol,
                "live_vol": live_vol,
                "vol_mult": vol_mult,
                "buy_vol": buy_vol,
                "sell_vol": sell_vol,
                "buy_pct": buy_pct,
                "sell_pct": sell_pct,
                "price": price,
                "price_change": price_change
            }
    except Exception:
        pass
    return None

def main():
    print("🌍 بدء فحص السوق الكامل (السيولة اللحظية)...")
    cache = load_cache()
    now = time.time()

    try:
        tickers = fetch_all_spot_tickers()
    except Exception as e:
        print(f"❌ تعذر جلب بيانات السبوت: {e}")
        return

    if not tickers:
        print("ℹ️ لا توجد عملات سبوت مطابقة للحد الأدنى للسيولة.")
        return

    print(f"🔍 جاري فحص {len(tickers)} عملة نشطة في السوق...")
    
    # 🔴 فحص كل العملات (وليس فقط 50)
    candidates = tickers
    results = []

    # رفعنا عدد العمال إلى 25 لإنهاء الفحص بسرعة دون حظر
    with ThreadPoolExecutor(max_workers=25) as executor:
        futures = {executor.submit(check_live_spike, t["symbol"]): t["symbol"] for t in candidates}
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                results.append(res)

    # ترتيب النتائج (الأقوى انفجاراً أولاً)
    results.sort(key=lambda x: x["vol_mult"], reverse=True)

    alerts_sent = 0
    for item in results:
        sym = item["symbol"]
        last_alert_ts = cache.get(sym, {}).get("last_alert_ts", 0)

        if now - last_alert_ts >= COOLDOWN_SECONDS:
            icon = "🟢" if item["buy_pct"] >= 50 else "🔴"
            flow = "دخول سيولة شرائية" if item["buy_pct"] >= 50 else "خروج سيولة بيعية"
            
            msg = (
                f"🚨 <b>انفجار سيولة لحظي • {sym}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"⚡ السيولة (الدقيقة الحالية): <b>${item['live_vol']:,.0f}</b>\n"
                f"🔥 مضاعف الانفجار: <b>{item['vol_mult']:.1f}x</b> (عن المتوسط)\n"
                f"{icon} الاتجاه: <b>{flow}</b>\n"
                f"📊 الشراء: <b>{item['buy_pct']:.1f}%</b> (${item['buy_vol']:,.0f})\n"
                f"📉 البيع: <b>{item['sell_pct']:.1f}%</b> (${item['sell_vol']:,.0f})\n"
                f"💵 السعر: <b>{item['price']}</b> ({item['price_change']:+.2f}%)"
            )
            
            if send_telegram(msg):
                if sym not in cache: cache[sym] = {}
                cache[sym]["last_alert_ts"] = now
                cache[sym]["quote_vol"] = item["live_vol"]
                alerts_sent += 1

    save_cache(cache)
    print(f"✅ انتهى فحص السوق بالكامل. تم إرسال {alerts_sent} تنبيهات.")

if __name__ == "__main__":
    main()

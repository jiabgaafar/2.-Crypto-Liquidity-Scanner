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

# ⚙️ الإعدادات المتوازنة (لضمان إشارات مستمرة)
MIN_24H_VOLUME = 1_000_000        
MIN_LIVE_VOLUME = 10_000           
VOL_SPIKE_MULTIPLIER = 2.0         
MIN_DOMINANCE_PCT = 55.0           
COOLDOWN_SECONDS = 900             

STABLE_COINS = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR"}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 BinanceSpotWatcher/13.0"})

def spot_get(path: str, params: dict | None = None, timeout: int = 15) -> requests.Response:
    last_err = None
    for base in SPOT_BASES:
        try:
            res = session.get(f"{base}{path}", params=params, timeout=timeout)
            if res.status_code == 451 or res.status_code == 429:
                continue 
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

def format_money(amount):
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    success = False
    for chat_id in CHAT_IDS:
        try:
            payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}
            res = session.post(url, json=payload, timeout=15)
            res_json = res.json()
            if res_json.get("ok"):
                success = True
            else:
                print(f"❌ فشل الإرسال إلى {chat_id}: {res_json.get('description')}")
            if res.status_code == 429:
                retry_after = res_json.get("parameters", {}).get("retry_after", 5)
                time.sleep(retry_after)
                session.post(url, json=payload, timeout=15)
        except Exception as e: 
            print(f"❌ خطأ في الاتصال: {e}")
        time.sleep(1.5)
    return success

def fetch_all_spot_tickers() -> list[dict]:
    res = spot_get("/api/v3/ticker/24hr", timeout=20)
    raw = res.json()
    usdt_pairs = []
    
    for item in raw:
        if not isinstance(item, dict): continue
        sym = str(item.get("symbol", ""))
        if not sym.endswith("USDT"): continue
        
        base_coin = sym.replace("USDT", "")
        if base_coin in STABLE_COINS: continue
        
        if float(item.get("quoteVolume", 0.0) or 0.0) >= MIN_24H_VOLUME:
            usdt_pairs.append(item)
            
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0.0) or 0.0), reverse=True)
    return usdt_pairs

def check_confirmed_spike(symbol: str) -> dict | None:
    try:
        res_1m = spot_get("/api/v3/klines", params={"symbol": symbol, "interval": "1m", "limit": 20}, timeout=10)
        klines_1m = res_1m.json()
        
        res_5m = spot_get("/api/v3/klines", params={"symbol": symbol, "interval": "5m", "limit": 12}, timeout=10)
        klines_5m = res_5m.json()

        if not klines_1m or len(klines_1m) < 20 or not klines_5m or len(klines_5m) < 12:
            return None
        
        last_closed_1m = klines_1m[-2]
        previous_1m = klines_1m[:-2]
        last_closed_5m = klines_5m[-2]
        
        live_vol = float(last_closed_1m[7])
        if live_vol < MIN_LIVE_VOLUME: return None
            
        avg_vol_1m = sum(float(c[7]) for c in previous_1m) / len(previous_1m)
        if avg_vol_1m == 0: avg_vol_1m = 1.0
        vol_mult = live_vol / avg_vol_1m
        
        if vol_mult < VOL_SPIKE_MULTIPLIER: return None
            
        buy_vol = float(last_closed_1m[10])
        sell_vol = live_vol - buy_vol
        buy_pct = (buy_vol / live_vol) * 100
        sell_pct = 100 - buy_pct

        close_price_1m = float(last_closed_1m[4])
        
        highest_price_20m = max(float(c[2]) for c in previous_1m)
        lowest_price_20m = min(float(c[3]) for c in previous_1m)
        
        open_5m = float(last_closed_5m[1])
        close_5m = float(last_closed_5m[4])
        
        signal_type = None
        
        # 🟢 حالات الصعود
        if close_price_1m > highest_price_20m and close_5m > open_5m:
            if buy_pct >= MIN_DOMINANCE_PCT:
                signal_type = "BUY"
                
        # 🔴 حالات النزول
        elif close_price_1m < lowest_price_20m and close_5m < open_5m:
            if sell_pct >= MIN_DOMINANCE_PCT:
                signal_type = "SELL"
                
        if not signal_type: return None

        price_change_5m = ((close_5m - open_5m) / open_5m) * 100 if open_5m > 0 else 0

        return {
            "symbol": symbol,
            "live_vol": live_vol,
            "vol_mult": vol_mult,
            "buy_pct": buy_pct,
            "sell_pct": sell_pct,
            "buy_vol": buy_vol,
            "sell_vol": sell_vol,
            "price": close_price_1m,
            "price_change": price_change_5m,
            "signal_type": signal_type
        }
    except Exception:
        pass
    return None

def main():
    print("🌍 بدء فحص السوق (نظام الإرسال الفوري)...")
    cache = load_cache()
    now = time.time()

    try:
        tickers = fetch_all_spot_tickers()
    except Exception as e:
        print(f"❌ تعذر جلب البيانات: {e}")
        return

    print(f"🔍 جاري فحص {len(tickers)} عملة نشطة...")
    
    alerts_sent = 0
    
    # 🔴 هنا السحر: نفحص ونرسل في نفس اللحظة
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(check_confirmed_spike, t["symbol"]): t["symbol"] for t in tickers}
        
        for fut in as_completed(futures):
            item = fut.result()
            if not item: continue
            
            sym = item["symbol"]
            last_alert_ts = cache.get(sym, {}).get("last_alert_ts", 0)

            # التحقق من الذاكرة قبل الإرسال
            if now - last_alert_ts >= COOLDOWN_SECONDS:
                
                if item["signal_type"] == "BUY":
                    icon = "🚀"
                    title = "اختراق حقيقي (BUY) مؤكد"
                    buy_line = f"🟢 قوة الشراء: <b>{item['buy_pct']:.1f}%</b> ({format_money(item['buy_vol'])})"
                    sell_line = f"🔴 قوة البيع: <b>{item['sell_pct']:.1f}%</b>"
                else:
                    icon = "🩸"
                    title = "كسر حقيقي (SELL) مؤكد"
                    buy_line = f"🟢 قوة الشراء: <b>{item['buy_pct']:.1f}%</b>"
                    sell_line = f"🔴 قوة البيع: <b>{item['sell_pct']:.1f}%</b> ({format_money(item['sell_vol'])})"

                msg = (
                    f"{icon} <b>{title} • {item['symbol']}</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"⚡ السيولة (شمعة مغلقة): <b>{format_money(item['live_vol'])}</b>\n"
                    f"🔥 مضاعف الانفجار: <b>{item['vol_mult']:.1f}x</b>\n"
                    f"💵 سعر الإغلاق: <b>{item['price']}</b> ({item['price_change']:+.2f}%)\n"
                    f"{buy_line}\n"
                    f"{sell_line}\n"
                    f"💡 <i>تم التأكيد بإغلاق الشمعة لتجنب الاختراقات الوهمية.</i>"
                )
                
                # إرسال فوري بمجرد أن تتحقق الشروط
                if send_telegram(msg):
                    if sym not in cache: cache[sym] = {}
                    cache[sym]["last_alert_ts"] = now
                    alerts_sent += 1
                    save_cache(cache) # حفظ الذاكرة فوراً بعد كل إرسال

    save_cache(cache)
    print(f"✅ انتهى الفحص. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

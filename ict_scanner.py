import os
import json
import time
import requests
import pandas as pd
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from smartmoneyconcepts import smc

# ==========================================
# ⚙️ الإعدادات
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "ict_cache.json"

BINANCE_BASE = "https://data-api.binance.vision"
TIMEFRAME = "15m" 
COOLDOWN_SECONDS = 3600 # منع تكرار نفس الإشارة لمدة ساعة

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Scanner/3.0"})

# ==========================================
# 🛠️ الدوال المساعدة
# ==========================================
def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f: return json.load(f)
        except: return {}
    return {}

def save_cache(cache):
    with open(CACHE_FILE, "w") as f: json.dump(cache, f, ensure_ascii=False, indent=2)

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for cid in CHAT_IDS:
        try:
            session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
        except Exception as e:
            print(f"خطأ إرسال: {e}")
        time.sleep(1.5)

def format_money(amount):
    if amount >= 1_000_000_000: return f"${amount/1_000_000_000:.2f}B"
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def get_top_symbols():
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", timeout=15)
        res.raise_for_status()
        tickers = res.json()
        
        valid = []
        for t in tickers:
            if not t["symbol"].endswith("USDT"): continue
            base = t["symbol"].replace("USDT", "")
            if base in STABLE_COINS: continue
            valid.append(t)
            
        valid.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
        return [t["symbol"] for t in valid[:100]]
    except Exception as e:
        print(f"فشل جلب العملات: {e}")
        return []

def get_klines(symbol):
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": TIMEFRAME, "limit": 200}, timeout=10)
        if res.status_code != 200: return None
        data = res.json()
        df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        return df
    except Exception:
        return None

# ==========================================
# 🧠 منطق ICT (SMC)
# ==========================================
def analyze_ict(symbol):
    df = get_klines(symbol)
    if df is None or len(df) < 50: return None

    try:
        fvg = smc.fvg(df, join_consecutive=True)
        recent_fvgs = fvg.dropna(subset=['FVG'])
        if recent_fvgs.empty: return None

        last_fvg = recent_fvgs.iloc[-1]
        fvg_type = float(last_fvg['FVG'])
        current_price = float(df['close'].iloc[-1])

        if fvg_type == 1:
            entry = float(last_fvg['Top'])
            sl = float(last_fvg['Bottom']) - (float(last_fvg['Bottom']) * 0.001)
            tp = entry + (entry - sl) * 2
            signal = "LONG"
        elif fvg_type == -1:
            entry = float(last_fvg['Bottom'])
            sl = float(last_fvg['Top']) + (float(last_fvg['Top']) * 0.001)
            tp = entry - (sl - entry) * 2
            signal = "SHORT"
        else:
            return None

        if abs(current_price - entry) / entry > 0.005:
            return None

        ticker_data = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=5).json()
        vol = float(ticker_data.get('quoteVolume', 0))

        return {
            "symbol": symbol,
            "signal": signal,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "vol": vol,
            "time": df['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }
    except Exception:
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء ماسح ICT (أعلى 100 عملة - إرسال كل الإشارات)...")
    cache = load_cache()
    now = time.time()

    symbols = get_top_symbols()
    if not symbols:
        print("لا توجد عملات للفحص.")
        return

    print(f"🔍 جاري فحص {len(symbols)} عملة...")
    results = []

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(analyze_ict, sym): sym for sym in symbols}
        for future in as_completed(futures):
            res = future.result()
            if res:
                results.append(res)

    # ترتيب النتائج حسب أعلى سيولة (لإعطاء الأولوية للعملات الكبيرة في العرض)
    results.sort(key=lambda x: x['vol'], reverse=True)

    alerts_sent = 0
    for r in results:
        cache_key = f"{r['symbol']}_{r['signal']}_{r['entry']:.4f}"
        if cache_key in cache and now - cache[cache_key] < COOLDOWN_SECONDS:
            continue

        icon = "🚀" if r['signal'] == "LONG" else "🩸"
        title = "شراء (LONG)" if r['signal'] == "LONG" else "بيع (SHORT)"
        
        msg = (
            f"{icon} <b>إشارة ICT • {title} • {r['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"⏱️ <b>الفريم:</b> {TIMEFRAME}\n"
            f"💵 <b>الدخول:</b> <code>{r['entry']:.4f}</code>\n"
            f"🛑 <b>وقف الخسارة:</b> <code>{r['sl']:.4f}</code>\n"
            f"🎯 <b>أخذ الربح:</b> <code>{r['tp']:.4f}</code>\n"
            f"💧 <b>سيولة 24س:</b> {format_money(r['vol'])}\n"
            f"📅 <b>الوقت:</b> {r['time']} UTC"
        )
        send_telegram(msg)
        alerts_sent += 1
        
        cache[cache_key] = now
        save_cache(cache)
        time.sleep(2) # تأخير بسيط لمنع حظر تيليجرام

    if alerts_sent == 0:
        print("ℹ️ لا توجد فرص ICT حالياً في أعلى 100 عملة.")
        if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
            send_telegram("✅ <b>ماسح ICT يعمل!</b>\nتم فحص أعلى 100 عملة، ولا توجد فرص FVG حالياً.")

    print(f"✅ انتهى التشغيل. تم فحص {len(symbols)} عملة. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

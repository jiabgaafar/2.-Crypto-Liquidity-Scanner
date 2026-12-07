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
COOLDOWN_SECONDS = 3600 
MAX_ALERTS = 5 

BLACKLIST = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD",
    "NVDA", "TSLA", "GOOGL", "QQQB", "XAUT", "PAXG", "AAPL", "META", "AMZN" 
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Scanner/7.0 (MTF)"})

# ==========================================
# 🛠️ الدوال المساعدة
# ==========================================
def format_price(price):
    if price >= 100: return f"{price:,.2f}"
    elif price >= 1: return f"{price:.4f}"
    elif price >= 0.01: return f"{price:.5f}"
    elif price >= 0.0001: return f"{price:.6f}"
    else: return f"{price:.8f}"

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
        except Exception: pass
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
            if base in BLACKLIST: continue
            if float(t["quoteVolume"]) < 5_000_000: continue
            valid.append(t)
        valid.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
        return [t["symbol"] for t in valid[:100]]
    except Exception:
        return []

def get_klines(symbol, interval, limit=100):
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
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
# 🧠 منطق ICT (متعدد الأطر الزمنية MTF)
# ==========================================
def analyze_ict(symbol):
    try:
        # 1. الاتجاه العام (4 ساعات)
        df_4h = get_klines(symbol, "4h", 50)
        if df_4h is None or len(df_4h) < 50: return None
        
        ema_50_4h = df_4h['close'].ewm(span=50, adjust=False).mean()
        trend_4h = "BULLISH" if df_4h['close'].iloc[-1] > ema_50_4h.iloc[-1] else "BEARISH"

        # 2. الهيكل (15 دقيقة)
        df_15m = get_klines(symbol, "15m", 100)
        if df_15m is None: return None
        fvg_15m = smc.fvg(df_15m, join_consecutive=True).dropna(subset=['FVG'])
        if fvg_15m.empty: return None
        last_fvg_15m = fvg_15m.iloc[-1]
        fvg_type_15m = float(last_fvg_15m['FVG'])

        # 3. الدخول (5 دقائق)
        df_5m = get_klines(symbol, "5m", 100)
        if df_5m is None: return None
        fvg_5m = smc.fvg(df_5m, join_consecutive=True).dropna(subset=['FVG'])
        if fvg_5m.empty: return None
        last_fvg_5m = fvg_5m.iloc[-1]
        fvg_type_5m = float(last_fvg_5m['FVG'])
        
        current_price = float(df_5m['close'].iloc[-1])
        
        signal = None
        
        # شراء: ترند 4H صاعد + فجوة 15m صاعدة + فجوة 5m صاعدة
        if trend_4h == "BULLISH" and fvg_type_15m == 1 and fvg_type_5m == 1:
            signal = "LONG"
            entry = float(last_fvg_5m['Top'])
            # وقف خسارة أوسع: أسفل فجوة 15 دقيقة بهامش 0.5%
            sl = float(last_fvg_15m['Bottom']) * 0.995 
            risk = entry - sl
            if risk <= 0: return None
            # هدف أكبر: 3 أضعاف الوقف
            tp = entry + (risk * 3)
            
        # بيع: ترند 4H هابط + فجوة 15m هابطة + فجوة 5m هابطة
        elif trend_4h == "BEARISH" and fvg_type_15m == -1 and fvg_type_5m == -1:
            signal = "SHORT"
            entry = float(last_fvg_5m['Bottom'])
            # وقف خسارة أوسع: أعلى فجوة 15 دقيقة بهامش 0.5%
            sl = float(last_fvg_15m['Top']) * 1.005
            risk = sl - entry
            if risk <= 0: return None
            # هدف أكبر: 3 أضعاف الوقف
            tp = entry - (risk * 3)

        if not signal: return None

        # التأكد من أن السعر الحالي قريب من منطقة الدخول (لا نطارد السعر)
        if abs(current_price - entry) / entry > 0.01: 
            return None

        ticker_data = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=5).json()
        vol = float(ticker_data.get('quoteVolume', 0))

        return {
            "symbol": symbol, "signal": signal, "trend": trend_4h,
            "entry": entry, "sl": sl, "tp": tp, "vol": vol,
            "time": df_5m['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }
    except Exception as e:
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء ماسح ICT (تحليل 4H/15M - دخول 5M)...")
    cache = load_cache()
    now = time.time()
    symbols = get_top_symbols()
    
    results = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(analyze_ict, sym): sym for sym in symbols}
        for future in as_completed(futures):
            res = future.result()
            if res: results.append(res)

    results.sort(key=lambda x: x['vol'], reverse=True)

    alerts_sent = 0
    for r in results:
        if alerts_sent >= MAX_ALERTS: break
            
        cache_key = f"{r['symbol']}_{r['signal']}_{r['entry']:.4f}"
        if cache_key in cache and now - cache[cache_key] < COOLDOWN_SECONDS:
            continue

        icon = "🚀" if r['signal'] == "LONG" else "🩸"
        title = "شراء (LONG)" if r['signal'] == "LONG" else "بيع (SHORT)"
        trend_icon = "🟢 صاعد" if r['trend'] == "BULLISH" else "🔴 هابط"
        
        msg = (
            f"{icon} <b>إشارة ICT • {title} • {r['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 <b>الاتجاه العام (4H):</b> {trend_icon}\n"
            f"💵 <b>الدخول (5m):</b> <code>{format_price(r['entry'])}</code>\n"
            f"🛑 <b>وقف الخسارة:</b> <code>{format_price(r['sl'])}</code>\n"
            f"🎯 <b>أخذ الربح (1:3):</b> <code>{format_price(r['tp'])}</code>\n"
            f"💧 <b>سيولة 24س:</b> {format_money(r['vol'])}\n"
            f"📅 <b>الوقت:</b> {r['time']} UTC"
        )
        send_telegram(msg)
        cache[cache_key] = now
        save_cache(cache)
        alerts_sent += 1
        time.sleep(2)

    print(f"✅ انتهى التشغيل. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

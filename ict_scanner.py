import os
import json
import time
import requests
import pandas as pd
import numpy as np
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

# ==========================================
# ⚙️ الإعدادات
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "ict_cache.json"

BINANCE_BASE = "https://data-api.binance.vision"
TIMEFRAME = "15m" 
COOLDOWN_SECONDS = 7200 
MIN_VOLUME_24H = 5_000_000 

BLACKLIST = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD",
    "NVDA", "TSLA", "GOOGL", "QQQB", "XAUT", "PAXG", "AAPL", "META", "AMZN" 
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_OB_Sniper/3.0"})

# ==========================================
# 🛠️ الدوال المساعدة
# ==========================================
def format_price(price):
    if price >= 100: return f"{price:,.2f}"
    elif price >= 1: return f"{price:.4f}"
    elif price >= 0.01: return f"{price:.5f}"
    elif price >= 0.0001: return f"{price:.6f}"
    else: return f"{price:.8f}"

def format_money(amount):
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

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
            res = session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
            if res.status_code == 429:
                time.sleep(res.json().get("parameters", {}).get("retry_after", 5))
                session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML"}, timeout=15)
        except: pass
        time.sleep(1.5)

def get_top_symbols():
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", timeout=15)
        tickers = res.json()
        valid = []
        for t in tickers:
            if not t["symbol"].endswith("USDT"): continue
            base = t["symbol"].replace("USDT", "")
            if base in BLACKLIST: continue
            if float(t["quoteVolume"]) < MIN_VOLUME_24H: continue
            valid.append(t)
        valid.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
        return [t["symbol"] for t in valid[:100]]
    except: return []

def get_klines(symbol, interval, limit=100):
    time.sleep(0.1)
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        if res.status_code != 200: return None
        data = res.json()
        df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']: df[col] = df[col].astype(float)
        return df
    except: return None

# ==========================================
# 🧠 منطق ICT (Sweep + MSS + FVG + OB)
# ==========================================
def get_order_block(df, mss_index, is_long):
    """البحث عن آخر شمعة عكسية قبل كسر الهيكل (Order Block)"""
    start = max(0, mss_index - 10)
    for i in range(mss_index - 1, start, -1):
        row = df.iloc[i]
        if is_long and row['close'] < row['open']: # شمعة حمراء قبل الاندفاع الصاعد
            return {"top": row['high'], "bottom": row['low'], "idx": i}
        elif not is_long and row['close'] > row['open']: # شمعة خضراء قبل الاندفاع الهابط
            return {"top": row['high'], "bottom": row['low'], "idx": i}
    return None

def analyze_ict(symbol):
    df = get_klines(symbol, TIMEFRAME, limit=100)
    if df is None or len(df) < 50: return None

    try:
        # إضافة أعمدة مساعدة
        df['is_bullish'] = df['close'] > df['open']
        df['is_bearish'] = df['close'] < df['open']
        
        # 1. تحديد السوينغ
        window = 3
        df['swing_high'] = df['high'].rolling(window*2+1, center=True).max()
        df['swing_low'] = df['low'].rolling(window*2+1, center=True).min()
        
        last_swing_low = df['swing_low'].dropna().iloc[-1] if not df['swing_low'].dropna().empty else None
        last_swing_high = df['swing_high'].dropna().iloc[-1] if not df['swing_high'].dropna().empty else None

        if last_swing_low is None or last_swing_high is None: return None

        current_price = df['close'].iloc[-1]
        
        # البحث في آخر 15 شمعة عن النموذج
        start_idx = len(df) - 15
        signal = None
        entry = current_price
        sl = None
        tp = None
        ob_info = None

        for i in range(start_idx, len(df) - 1):
            # --- حالة الشراء (LONG) ---
            # أ) سحب سيولة أسفل قاع سابق
            if df['low'].iloc[i] < last_swing_low and df['close'].iloc[i] > last_swing_low:
                # ب) البحث عن كسر هيكل (MSS) في الشموع التالية
                for j in range(i+1, min(i+5, len(df))):
                    if df['close'].iloc[j] > last_swing_high:
                        # ج) البحث عن بلوك أوامر (OB) قبل الكسر
                        ob = get_order_block(df, j, is_long=True)
                        # د) البحث عن فجوة (FVG) في نفس منطقة الكسر
                        fvg_found = False
                        if j >= 2 and df['low'].iloc[j] > df['high'].iloc[j-2]:
                            fvg_found = True
                            
                        if ob and fvg_found:
                            # تأكيد أن السعر الحالي قريب من مناطق الدخول (الفجوة أو البلوك)
                            if ob['bottom'] <= current_price <= ob['top'] * 1.01:
                                signal = "LONG"
                                entry = current_price
                                sl = ob['bottom'] * 0.995 # وقف الخسارة أسفل البلوك
                                risk = entry - sl
                                tp = entry + (risk * 2.0)
                                ob_info = ob
                                break
                if signal: break

            # --- حالة البيع (SHORT) ---
            # أ) سحب سيولة أعلى قمة سابقة
            elif df['high'].iloc[i] > last_swing_high and df['close'].iloc[i] < last_swing_high:
                # ب) البحث عن كسر هيكل (MSS) لأسفل
                for j in range(i+1, min(i+5, len(df))):
                    if df['close'].iloc[j] < last_swing_low:
                        # ج) البحث عن بلوك أوامر قبل الكسر
                        ob = get_order_block(df, j, is_long=False)
                        # د) البحث عن فجوة هابطة
                        fvg_found = False
                        if j >= 2 and df['high'].iloc[j] < df['low'].iloc[j-2]:
                            fvg_found = True
                            
                        if ob and fvg_found:
                            if ob['bottom'] * 0.99 <= current_price <= ob['top']:
                                signal = "SHORT"
                                entry = current_price
                                sl = ob['top'] * 1.005 # وقف الخسارة فوق البلوك
                                risk = sl - entry
                                tp = entry - (risk * 2.0)
                                ob_info = ob
                                break
                if signal: break

        if not signal: return None

        ticker = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=5).json()
        vol = float(ticker.get('quoteVolume', 0))

        return {
            "symbol": symbol,
            "signal": signal,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "vol": vol,
            "ob_top": ob_info['top'],
            "ob_bottom": ob_info['bottom'],
            "time": df['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }

    except Exception:
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء قناص ICT (Sweep + MSS + FVG + OB)...")
    cache = load_cache()
    now = time.time()
    symbols = get_top_symbols()
    
    print(f"🔍 جاري فحص {len(symbols)} عملة...")
    results = []

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(analyze_ict, sym): sym for sym in symbols}
        for future in as_completed(futures):
            res = future.result()
            if res: results.append(res)

    results.sort(key=lambda x: x['vol'], reverse=True)

    alerts_sent = 0
    for r in results:
        cache_key = f"{r['symbol']}_{r['signal']}_{r['entry']:.4f}"
        if cache_key in cache and now - cache[cache_key] < COOLDOWN_SECONDS: continue

        icon = "🚀" if r['signal'] == "LONG" else "🩸"
        title = "شراء (LONG)" if r['signal'] == "LONG" else "بيع (SHORT)"
        
        risk = abs(r['entry'] - r['sl'])
        reward = abs(r['tp'] - r['entry'])
        rr = reward / risk if risk > 0 else 0

        msg = (
            f"{icon} <b>إشارة ICT المتقدمة (OB) • {title} • {r['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 <b>الفريم:</b> {TIMEFRAME}\n"
            f"🛡️ <b>بلوك الأوامر (OB):</b> <code>{format_price(r['ob_bottom'])} - {format_price(r['ob_top'])}</code>\n"
            f"💵 <b>الدخول:</b> <code>{format_price(r['entry'])}</code>\n"
            f"🛑 <b>وقف الخسارة:</b> <code>{format_price(r['sl'])}</code>\n"
            f"🎯 <b>الهدف:</b> <code>{format_price(r['tp'])}</code>\n"
            f"📈 <b>نسبة R:R:</b> 1:{rr:.1f}\n"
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

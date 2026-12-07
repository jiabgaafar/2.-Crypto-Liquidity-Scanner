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
COOLDOWN_SECONDS = 7200 
MIN_QUALITY_SCORE = 70 # 🔴 الحد الأدنى لقبول الإشارة (الدرجة A فقط)

BLACKLIST = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD",
    "NVDA", "TSLA", "GOOGL", "QQQB", "XAUT", "PAXG", "AAPL", "META", "AMZN" 
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Elite_Scanner/3.0"})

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
            res = session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
            # معالجة الحظر المؤقت من تيليجرام إذا أرسلنا إشارات كثيرة
            if res.status_code == 429:
                retry = res.json().get("parameters", {}).get("retry_after", 5)
                print(f"⚠️ حظر مؤقت من تيليجرام، انتظار {retry} ثانية...")
                time.sleep(retry)
                session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML"}, timeout=15)
        except: pass
        time.sleep(1.5) # تأخير بين كل رسالة وأخرى لحماية البوت من الحظر

def format_money(amount):
    if amount >= 1_000_000_000: return f"${amount/1_000_000_000:.2f}B"
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def get_all_symbols():
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", timeout=15)
        tickers = res.json()
        valid = []
        for t in tickers:
            if not t["symbol"].endswith("USDT"): continue
            base = t["symbol"].replace("USDT", "")
            if base in BLACKLIST: continue
            if float(t["quoteVolume"]) < 1_000_000: continue 
            valid.append(t)
        valid.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
        return [t["symbol"] for t in valid]
    except: return []

def get_klines(symbol, interval, limit=100):
    time.sleep(0.15) 
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        if res.status_code == 429:
            time.sleep(2)
            res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        
        if res.status_code != 200: return None
        data = res.json()
        df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']: df[col] = df[col].astype(float)
        return df
    except: return None

# ==========================================
# 🏆 نظام تقييم الجودة (Quality Score)
# ==========================================
def calculate_quality_score(df_4h, active_ob, entry, sl, tp, vol):
    score = 0
    # 1. قوة الاتجاه
    ema_50 = df_4h['close'].ewm(span=50, adjust=False).mean()
    current_price = df_4h['close'].iloc[-1]
    distance = abs(current_price - ema_50.iloc[-1]) / current_price
    if distance > 0.02: score += 20
    elif distance > 0.01: score += 10
    else: score += 5

    # 2. قوة بلوك الأوامر
    ob_height = active_ob['Top'] - active_ob['Bottom']
    atr = (df_4h['high'] - df_4h['low']).rolling(14).mean().iloc[-1]
    if ob_height > (atr * 0.5): score += 30
    elif ob_height > (atr * 0.2): score += 20
    else: score += 10

    # 3. R:R
    risk = abs(entry - sl)
    reward = abs(tp - entry)
    if risk == 0: return 0
    rr = reward / risk
    if rr >= 3.0: score += 15
    elif rr >= 2.0: score += 10
    elif rr >= 1.5: score += 5

    # 4. السيولة
    if vol >= 100_000_000: score += 15
    elif vol >= 50_000_000: score += 10
    elif vol >= 20_000_000: score += 5

    # 5. كفاءة الارتداد
    score += 20
    return score

# ==========================================
# 🧠 منطق ICT
# ==========================================
def analyze_ict_ob(symbol):
    try:
        df_4h = get_klines(symbol, "4h", 50)
        if df_4h is None or len(df_4h) < 50: return None
        
        ema_50_4h = df_4h['close'].ewm(span=50, adjust=False).mean()
        trend_4h = "BULLISH" if df_4h['close'].iloc[-1] > ema_50_4h.iloc[-1] else "BEARISH"

        df_15m = get_klines(symbol, "15m", 100)
        if df_15m is None: return None

        swing_hl = smc.swing_highs_lows(df_15m, swing_length=5)
        df_15m = pd.concat([df_15m, swing_hl], axis=1)
        ob = smc.ob(df_15m, swing_highs_lows=swing_hl, close_mitigation=False)
        df_15m = pd.concat([df_15m, ob], axis=1)

        current_price = float(df_15m['close'].iloc[-1])
        
        active_ob = None
        for i in range(len(df_15m)-1, -1, -1):
            row = df_15m.iloc[i]
            if pd.notna(row.get('OB')) and row.get('OB') != 0:
                ob_type = float(row.get('OB'))
                if trend_4h == "BULLISH" and ob_type == 1:
                    active_ob = row
                    break
                elif trend_4h == "BEARISH" and ob_type == -1:
                    active_ob = row
                    break
        
        if active_ob is None: return None
        
        ob_top, ob_bottom = float(active_ob['Top']), float(active_ob['Bottom'])
        signal, tp = None, None
        swing_points = df_15m.dropna(subset=['HighLow'])

        if trend_4h == "BULLISH" and current_price <= ob_top and current_price >= ob_bottom * 0.99:
            signal = "LONG"
            entry, sl = ob_top, ob_bottom * 0.99
            risk = entry - sl
            highs = swing_points[(swing_points['HighLow'] == 1) & (swing_points['Level'] > entry)]
            tp = float(highs['Level'].iloc[-1]) if not highs.empty else entry + (risk * 2)

        elif trend_4h == "BEARISH" and current_price >= ob_bottom and current_price <= ob_top * 1.01:
            signal = "SHORT"
            entry, sl = ob_bottom, ob_top * 1.01
            risk = sl - entry
            lows = swing_points[(swing_points['HighLow'] == -1) & (swing_points['Level'] < entry)]
            tp = float(lows['Level'].iloc[-1]) if not lows.empty else entry - (risk * 2)

        if not signal or not tp: return None
        
        if signal == "LONG" and tp < (entry + risk * 1.5): tp = entry + (risk * 2)
        if signal == "SHORT" and tp > (entry - risk * 1.5): tp = entry - (risk * 2)

        ticker_data = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=5).json()
        vol = float(ticker_data.get('quoteVolume', 0))

        quality = calculate_quality_score(df_4h, active_ob, entry, sl, tp, vol)
        
        # فلترة الإشارات: لا نرسل إلا إذا كانت الجودة 70 فأعلى
        if quality < MIN_QUALITY_SCORE: return None

        return {
            "symbol": symbol, "signal": signal, "trend": trend_4h,
            "entry": entry, "sl": sl, "tp": tp, "vol": vol,
            "quality": quality,
            "time": df_15m['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }
    except Exception:
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء الماسح الشامل (النخبة A+ فقط - بدون حد أقصى)...")
    cache = load_cache()
    now = time.time()
    symbols = get_all_symbols()
    
    print(f"🔍 جاري فحص {len(symbols)} عملة...")
    results = []
    
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(analyze_ict_ob, sym): sym for sym in symbols}
        for future in as_completed(futures):
            res = future.result()
            if res: results.append(res)

    # ترتيب النتائج حسب الجودة (الأعلى أولاً)، ثم السيولة
    results.sort(key=lambda x: (x['quality'], x['vol']), reverse=True)

    alerts_sent = 0
    for r in results:
        # 🔴 تم إزالة شرط الحد الأقصى (MAX_ALERTS)
        
        cache_key = f"{r['symbol']}_{r['signal']}_{r['entry']:.4f}"
        if cache_key in cache and now - cache[cache_key] < COOLDOWN_SECONDS: continue

        # التقييم اللفظي
        if r['quality'] >= 85: 
            grade = "🔥 A+ (ذهبية)"
        else: 
            grade = "✅ A (قوية جداً)"

        icon = "🚀" if r['signal'] == "LONG" else "🩸"
        title = "شراء (LONG)" if r['signal'] == "LONG" else "بيع (SHORT)"
        
        msg = (
            f"{icon} <b>إشارة ICT • {title} • {r['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🏆 <b>جودة الصفقة:</b> {r['quality']}/100 {grade}\n"
            f"📊 <b>الاتجاه (4H):</b> {'🟢 صاعد' if r['trend']=='BULLISH' else '🔴 هابط'}\n"
            f"💵 <b>الدخول:</b> <code>{format_price(r['entry'])}</code>\n"
            f"🛑 <b>وقف الخسارة:</b> <code>{format_price(r['sl'])}</code>\n"
            f"🎯 <b>الهدف:</b> <code>{format_price(r['tp'])}</code>\n"
            f"💧 <b>سيولة 24س:</b> {format_money(r['vol'])}\n"
            f"📅 <b>الوقت:</b> {r['time']} UTC"
        )
        send_telegram(msg)
        cache[cache_key] = now
        save_cache(cache)
        alerts_sent += 1
        time.sleep(2) # تأخير إجباري بين كل إشارة لعدم حظر تيليجرام

    print(f"✅ انتهى التشغيل. تم فحص {len(symbols)} عملة. تم إرسال {alerts_sent} إشارة نخبة.")

if __name__ == "__main__":
    main()

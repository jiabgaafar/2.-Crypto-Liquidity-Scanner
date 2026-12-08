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
TRADES_FILE = "ict_trades.json" # ملف تتبع الصفقات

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
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Tracker/5.0"})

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

def load_json(filepath):
    if os.path.exists(filepath):
        try:
            with open(filepath, "r") as f: return json.load(f)
        except: return {}
    return {}

def save_json(filepath, data):
    with open(filepath, "w") as f: json.dump(data, f, ensure_ascii=False, indent=2)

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
# 📊 نظام تتبع الصفقات (Trade Tracker)
# ==========================================
def monitor_open_trades():
    """فحص الصفقات المفتوحة ومعرفة من ضرب الهدف ومن ضرب الوقف"""
    print("🔍 جاري مراقبة الصفقات المفتوحة...")
    trades_data = load_json(TRADES_FILE)
    
    if "active" not in trades_data: trades_data["active"] = {}
    if "stats" not in trades_data: trades_data["stats"] = {"wins": 0, "losses": 0}
    
    active_trades = trades_data["active"]
    closed_trades_to_remove = []

    for trade_id, trade in active_trades.items():
        symbol = trade["symbol"]
        df = get_klines(symbol, TIMEFRAME, limit=20)
        if df is None: continue

        # نفحص الشموع التي جاءت بعد وقت الإشارة
        for i in range(len(df)-1, -1, -1):
            row = df.iloc[i]
            candle_time = row['time'].strftime("%Y-%m-%d %H:%M")
            if candle_time < trade["time"]: break # توقفنا عند وقت الإشارة

            high = row['high']
            low = row['low']
            
            if trade["type"] == "LONG":
                if low <= trade["sl"]:
                    # ضرب وقف الخسارة
                    trades_data["stats"]["losses"] += 1
                    msg = f"🔴 <b>ضرب وقف الخسارة (LOSS) • {symbol}</b>\n━━━━━━━━━━━━━━━━━━\n💵 الدخول: <code>{format_price(trade['entry'])}</code>\n🛑 الوقف: <code>{format_price(trade['sl'])}</code>\n📊 <b>الإحصائيات:</b> 🟢 {trades_data['stats']['wins']} ربح | 🔴 {trades_data['stats']['losses']} خسارة"
                    send_telegram(msg)
                    closed_trades_to_remove.append(trade_id)
                    break
                elif high >= trade["tp"]:
                    # تحقق الهدف
                    trades_data["stats"]["wins"] += 1
                    msg = f"🟢 <b>تحقق الهدف (WIN) • {symbol}</b>\n━━━━━━━━━━━━━━━━━━\n💵 الدخول: <code>{format_price(trade['entry'])}</code>\n🎯 الهدف: <code>{format_price(trade['tp'])}</code>\n📊 <b>الإحصائيات:</b> 🟢 {trades_data['stats']['wins']} ربح | 🔴 {trades_data['stats']['losses']} خسارة"
                    send_telegram(msg)
                    closed_trades_to_remove.append(trade_id)
                    break

            elif trade["type"] == "SHORT":
                if high >= trade["sl"]:
                    trades_data["stats"]["losses"] += 1
                    msg = f"🔴 <b>ضرب وقف الخسارة (LOSS) • {symbol}</b>\n━━━━━━━━━━━━━━━━━━\n💵 الدخول: <code>{format_price(trade['entry'])}</code>\n🛑 الوقف: <code>{format_price(trade['sl'])}</code>\n📊 <b>الإحصائيات:</b> 🟢 {trades_data['stats']['wins']} ربح | 🔴 {trades_data['stats']['losses']} خسارة"
                    send_telegram(msg)
                    closed_trades_to_remove.append(trade_id)
                    break
                elif low <= trade["tp"]:
                    trades_data["stats"]["wins"] += 1
                    msg = f"🟢 <b>تحقق الهدف (WIN) • {symbol}</b>\n━━━━━━━━━━━━━━━━━━\n💵 الدخول: <code>{format_price(trade['entry'])}</code>\n🎯 الهدف: <code>{format_price(trade['tp'])}</code>\n📊 <b>الإحصائيات:</b> 🟢 {trades_data['stats']['wins']} ربح | 🔴 {trades_data['stats']['losses']} خسارة"
                    send_telegram(msg)
                    closed_trades_to_remove.append(trade_id)
                    break

    # إزالة الصفقات المغلقة
    for trade_id in closed_trades_to_remove:
        del active_trades[trade_id]

    save_json(TRADES_FILE, trades_data)

# ==========================================
# 🧠 فحص الاتجاه العام (MTF Filter)
# ==========================================
def check_higher_timeframe_trend(symbol, signal_type):
    try:
        df_1h = get_klines(symbol, "1h", limit=50)
        if df_1h is None: return False
        ema_1h = df_1h['close'].ewm(span=50, adjust=False).mean().iloc[-1]
        trend_1h = "BULLISH" if df_1h['close'].iloc[-1] > ema_1h else "BEARISH"

        df_4h = get_klines(symbol, "4h", limit=50)
        if df_4h is None: return False
        ema_4h = df_4h['close'].ewm(span=50, adjust=False).mean().iloc[-1]
        trend_4h = "BULLISH" if df_4h['close'].iloc[-1] > ema_4h else "BEARISH"

        if signal_type == "LONG" and trend_1h == "BULLISH" and trend_4h == "BULLISH": return True
        if signal_type == "SHORT" and trend_1h == "BEARISH" and trend_4h == "BEARISH": return True
        return False
    except: return False

# ==========================================
# 🧠 منطق ICT (Sweep + MSS + FVG + OB)
# ==========================================
def get_order_block(df, mss_index, is_long):
    start = max(0, mss_index - 10)
    for i in range(mss_index - 1, start, -1):
        row = df.iloc[i]
        if is_long and row['close'] < row['open']:
            return {"top": row['high'], "bottom": row['low'], "idx": i}
        elif not is_long and row['close'] > row['open']:
            return {"top": row['high'], "bottom": row['low'], "idx": i}
    return None

def analyze_ict(symbol):
    df = get_klines(symbol, TIMEFRAME, limit=100)
    if df is None or len(df) < 50: return None

    try:
        df['is_bullish'] = df['close'] > df['open']
        df['is_bearish'] = df['close'] < df['open']
        
        window = 3
        df['swing_high'] = df['high'].rolling(window*2+1, center=True).max()
        df['swing_low'] = df['low'].rolling(window*2+1, center=True).min()
        
        last_swing_low = df['swing_low'].dropna().iloc[-1] if not df['swing_low'].dropna().empty else None
        last_swing_high = df['swing_high'].dropna().iloc[-1] if not df['swing_high'].dropna().empty else None

        if last_swing_low is None or last_swing_high is None: return None

        current_price = df['close'].iloc[-1]
        start_idx = len(df) - 15
        
        signal = None
        entry, sl, tp, ob_info = None, None, None, None

        for i in range(start_idx, len(df) - 1):
            if df['low'].iloc[i] < last_swing_low and df['close'].iloc[i] > last_swing_low:
                for j in range(i+1, min(i+5, len(df))):
                    if df['close'].iloc[j] > last_swing_high:
                        ob = get_order_block(df, j, is_long=True)
                        fvg_found = (j >= 2 and df['low'].iloc[j] > df['high'].iloc[j-2])
                        
                        if ob and fvg_found and (ob['bottom'] <= current_price <= ob['top'] * 1.01):
                            signal, entry, ob_info = "LONG", current_price, ob
                            sl, tp = ob['bottom'] * 0.995, entry + (entry - ob['bottom'] * 0.995) * 2.0
                            break
                if signal: break

            elif df['high'].iloc[i] > last_swing_high and df['close'].iloc[i] < last_swing_high:
                for j in range(i+1, min(i+5, len(df))):
                    if df['close'].iloc[j] < last_swing_low:
                        ob = get_order_block(df, j, is_long=False)
                        fvg_found = (j >= 2 and df['high'].iloc[j] < df['low'].iloc[j-2])
                        
                        if ob and fvg_found and (ob['bottom'] * 0.99 <= current_price <= ob['top']):
                            signal, entry, ob_info = "SHORT", current_price, ob
                            sl, tp = ob['top'] * 1.005, entry - (ob['top'] * 1.005 - entry) * 2.0
                            break
                if signal: break

        if not signal: return None

        is_aligned = check_higher_timeframe_trend(symbol, signal)
        if not is_aligned: return None

        ticker = session.get(f"{BINANCE_BASE}/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=5).json()
        vol = float(ticker.get('quoteVolume', 0))

        return {
            "symbol": symbol, "signal": signal, "entry": entry, "sl": sl, "tp": tp, "vol": vol,
            "ob_top": ob_info['top'], "ob_bottom": ob_info['bottom'],
            "time": df['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }

    except Exception:
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء قناص ICT (تتبع الصفقات + MTF)...")
    
    # 1. مراقبة الصفقات القديمة أولاً
    monitor_open_trades()

    # 2. البحث عن صفقات جديدة
    cache = load_json(CACHE_FILE)
    trades_data = load_json(TRADES_FILE)
    if "active" not in trades_data: trades_data["active"] = {}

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
            f"{icon} <b>إشارة ICT نخبوية • {title} • {r['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 <b>الفريم:</b> {TIMEFRAME}\n"
            f"📈 <b>الاتجاه العام:</b> 1H & 4H متوافقان ✅\n"
            f"🛡️ <b>بلوك الأوامر (OB):</b> <code>{format_price(r['ob_bottom'])} - {format_price(r['ob_top'])}</code>\n"
            f"💵 <b>الدخول:</b> <code>{format_price(r['entry'])}</code>\n"
            f"🛑 <b>وقف الخسارة:</b> <code>{format_price(r['sl'])}</code>\n"
            f"🎯 <b>الهدف:</b> <code>{format_price(r['tp'])}</code>\n"
            f"📈 <b>نسبة R:R:</b> 1:{rr:.1f}\n"
            f"💧 <b>سيولة 24س:</b> {format_money(r['vol'])}\n"
            f"📅 <b>الوقت:</b> {r['time']} UTC"
        )
        send_telegram(msg)
        
        # حفظ الإشارة في ذاكرة التكرار
        cache[cache_key] = now
        save_json(CACHE_FILE, cache)

        # 🔴 إضافة الصفقة إلى ملف المتابعة
        trade_id = f"{r['symbol']}_{int(now)}"
        trades_data["active"][trade_id] = {
            "symbol": r['symbol'],
            "type": r['signal'],
            "entry": r['entry'],
            "sl": r['sl'],
            "tp": r['tp'],
            "time": r['time']
        }
        
        alerts_sent += 1
        time.sleep(2)

    save_json(TRADES_FILE, trades_data)
    print(f"✅ انتهى التشغيل. تم إرسال {alerts_sent} إشارات جديدة.")

if __name__ == "__main__":
    main()

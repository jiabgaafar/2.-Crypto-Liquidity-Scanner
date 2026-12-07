import os
import json
import time
import requests
import pandas as pd
from datetime import datetime, timezone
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
SYMBOL = "BTCUSDT" 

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
        time.sleep(1)

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Scanner/1.1"})

def get_klines(symbol, interval, limit=200):
    try:
        res = session.get(f"{BINANCE_BASE}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        if res.status_code != 200: return None
        data = res.json()
        df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        return df
    except Exception as e:
        print(f"فشل جلب الشموع: {e}")
        return None

# ==========================================
# 🧠 منطق ICT (SMC) - المصحح
# ==========================================
def analyze_ict(symbol, df):
    try:
        # 1. اكتشاف FVG (فجوات القيمة العادلة)
        fvg = smc.fvg(df, join_consecutive=True)
        
        # تصفية الشموع التي تحتوي على FVG فقط
        recent_fvgs = fvg.dropna(subset=['FVG'])
        if recent_fvgs.empty:
            return None

        # آخر FVG تم اكتشافه
        last_fvg = recent_fvgs.iloc[-1]
        
        # تحويل النوع إلى float لضمان عدم حدوث خطأ
        fvg_type = float(last_fvg['FVG'])
        current_price = float(df['close'].iloc[-1])

        if fvg_type == 1: # FVG صاعد (دعم) -> شراء
            entry = float(last_fvg['Top'])
            sl = float(last_fvg['Bottom']) - (float(last_fvg['Bottom']) * 0.001)
            tp = entry + (entry - sl) * 2
            signal = "LONG"
        elif fvg_type == -1: # FVG هابط (مقاومة) -> بيع
            entry = float(last_fvg['Bottom'])
            sl = float(last_fvg['Top']) + (float(last_fvg['Top']) * 0.001)
            tp = entry - (sl - entry) * 2
            signal = "SHORT"
        else:
            return None

        # التأكد من أن السعر لم يبتعد كثيراً عن منطقة الدخول (أقل من 0.5%)
        if abs(current_price - entry) / entry > 0.005:
            return None

        return {
            "symbol": symbol,
            "signal": signal,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "time": df['time'].iloc[-1].strftime("%Y-%m-%d %H:%M")
        }
    except Exception as e:
        print(f"خطأ في تحليل ICT: {e}")
        return None

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🎯 بدء ماسح ICT...")
    cache = load_cache()
    now = time.time()

    df = get_klines(SYMBOL, TIMEFRAME)
    if df is None or len(df) < 50:
        print("لا توجد بيانات كافية.")
        return

    signal = analyze_ict(SYMBOL, df)
    if signal:
        cache_key = f"{signal['symbol']}_{signal['signal']}_{signal['entry']:.2f}"
        if cache_key in cache and now - cache[cache_key] < 3600:
            print("إشارة مكررة، تم تجاهلها.")
            return

        icon = "🚀" if signal['signal'] == "LONG" else "🩸"
        title = "شراء (LONG)" if signal['signal'] == "LONG" else "بيع (SHORT)"
        
        msg = (
            f"{icon} <b>إشارة ICT • {title} • {signal['symbol']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"⏱️ <b>الفريم:</b> {TIMEFRAME}\n"
            f"💵 <b>الدخول:</b> <code>{signal['entry']:.2f}</code>\n"
            f"🛑 <b>وقف الخسارة (SL):</b> <code>{signal['sl']:.2f}</code>\n"
            f"🎯 <b>أخذ الربح (TP):</b> <code>{signal['tp']:.2f}</code>\n"
            f"📅 <b>الوقت:</b> {signal['time']} UTC"
        )
        send_telegram(msg)
        print(f"✅ تم إرسال إشارة {signal['signal']} لـ {signal['symbol']}")
        
        cache[cache_key] = now
        save_cache(cache)
    else:
        print("ℹ️ لا توجد فرص ICT حالياً.")

if __name__ == "__main__":
    main()

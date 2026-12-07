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
TIMEFRAME = "15m" # الفريم الزمني للتحليل (يمكنك تغييره إلى 5m أو 1h)
SYMBOL = "BTCUSDT" # العملة (يمكنك إضافة قائمة عملات وتكرار الدالة)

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
session.headers.update({"User-Agent": "Mozilla/5.0 ICT_Scanner/1.0"})

def get_klines(symbol, interval, limit=200):
    """جلب شموع Binance بصيغة DataFrame"""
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
# 🧠 منطق ICT (SMC)
# ==========================================
def analyze_ict(symbol, df):
    """
    تحليل الشموع لاكتشاف فرص ICT.
    يعيد dict يحتوي على نوع الإشارة (LONG/SHORT)، الدخول، SL، TP.
    """
    # 1. اكتشاف الهيكل (Swing Highs/Lows و MSS/BOS)
    swing_hl = smc.swing_highs_lows(df, swing_length=5)
    df = pd.concat([df, swing_hl], axis=1)
    
    # 2. اكتشاف FVG (فجوات القيمة العادلة)
    fvg = smc.fvg(df, join_consecutive=True)
    df = pd.concat([df, fvg], axis=1)
    
    # 3. اكتشاف Order Blocks
    ob = smc.ob(df, swing_highs_lows=swing_hl, close_mitigation=False)
    df = pd.concat([df, ob], axis=1)

    # نبحث في آخر 20 شمعة عن إعداد
    recent_df = df.tail(20).copy()
    
    # تحديد آخر MSS
    # (MSS يحدث عندما يكسر السعر سوينغ عالي/منخفض عكس الاتجاه)
    # للتبسيط: نعتمد على أن smartmoneyconcepts تضع علامة على BOS/MSS
    
    # البحث عن FVG حديث لم يتم ملؤه
    last_fvg = None
    for i in range(len(recent_df)-1, -1, -1):
        row = recent_df.iloc[i]
        if pd.notna(row.get('FVG')) and row.get('FVG') != 0:
            last_fvg = row
            break

    if last_fvg is None:
        return None

    # تحديد الاتجاه بناءً على FVG
    # FVG = 1 يعني FVG صاعد (دعم)، FVG = -1 يعني FVG هابط (مقاومة)
    if last_fvg['FVG'] == 1: # FVG صاعد -> فرصة شراء (LONG)
        entry = last_fvg['Top'] # أو 50% من FVG
        sl = last_fvg['Bottom'] - (last_fvg['Bottom'] * 0.001) # وقف خسارة أسفل FVG
        tp = entry + (entry - sl) * 2 # هدف 1:2
        signal = "LONG"
    elif last_fvg['FVG'] == -1: # FVG هابط -> فرصة بيع (SHORT)
        entry = last_fvg['Bottom']
        sl = last_fvg['Top'] + (last_fvg['Top'] * 0.001)
        tp = entry - (sl - entry) * 2
        signal = "SHORT"
    else:
        return None

    # التحقق من أن السعر الحالي قريب من الدخول (لم يفت الأوان)
    current_price = df.iloc[-1]['close']
    if abs(current_price - entry) / entry > 0.005: # إذا ابتعد السعر أكثر من 0.5%
        return None

    return {
        "symbol": symbol,
        "signal": signal,
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "time": df.iloc[-1]['time'].strftime("%Y-%m-%d %H:%M")
    }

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
        # منع التكرار (نفس الإشارة خلال ساعة)
        cache_key = f"{signal['symbol']}_{signal['signal']}_{signal['entry']:.2f}"
        if cache_key in cache and now - cache[cache_key] < 3600:
            print("إشارة مكررة، تم تجاهلها.")
            return

        # إرسال الإشارة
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

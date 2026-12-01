import os
import json
import time
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import pandas as pd
import mplfinance as mpf
import io

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
EVENT_NAME = os.getenv("GITHUB_EVENT_NAME", "")

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 WhaleSniperBinance/1.0"})

TG_BASE      = "https://api.telegram.org/bot"
BINANCE_BASE = "https://data-api.binance.vision/api/v3"

# ⚙️ الإعدادات (متوازنة لتعمل بشكل مستمر وبدون إزعاج)
ANOMALY_THRESHOLD = 1.5       # الحساسية
COOLDOWN_MINUTES = 60         # وقت الانتظار قبل تكرار نفس العملة
MIN_24H_VOLUME = 300000       # الحد الأدنى لحجم اليوم (300 ألف دولار)
MIN_5M_VOLUME = 15000         # الحد الأدنى لسيولة 5 دقائق (15 ألف دولار)
MAX_PRICE_CHANGE = 15.0       
CACHE_FILE = "alert_cache.json"

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f: return json.load(f)
        except: return {}
    return {}

def save_cache(cache):
    with open(CACHE_FILE, "w") as f: json.dump(cache, f)

def format_price(price):
    if price >= 1: return f"{price:,.3f}"
    elif price >= 0.01: return f"{price:.5f}"
    elif price >= 0.0001: return f"{price:.6f}"
    return f"{price:.8f}"

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return False
    url = f"{TG_BASE}{BOT_TOKEN}/sendMessage"
    for chat_id in CHAT_IDS:
        try: 
            res = session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
            if res.status_code == 429:
                retry = res.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(retry)
                session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
        except Exception: pass
        time.sleep(1.5)

def send_telegram_photo(photo_buf, caption, chat_id):
    photo_buf.seek(0)
    url = f"{TG_BASE}{BOT_TOKEN}/sendPhoto"
    files = {'photo': ('chart.png', photo_buf, 'image/png')}
    data = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
    try:
        res = session.post(url, data=data, files=files, timeout=15)
        res_json = res.json()
        if res_json.get("ok"):
            print(f"✅ تم إرسال الصورة إلى: {chat_id}")
        elif res.status_code == 429:
            retry_after = res_json.get("parameters", {}).get("retry_after", 5)
            print(f"⚠️ تجاوز حد تيليجرام. الانتظار {retry_after} ثانية...")
            time.sleep(retry_after)
            photo_buf.seek(0)
            session.post(url, data=data, files=files, timeout=15)
    except Exception as e: 
        print(f"خطأ في الإرسال: {e}")
    time.sleep(2)

def generate_chart_image(symbol):
    try:
        res = session.get(f"{BINANCE_BASE}/klines", params={"symbol": symbol, "interval": "5m", "limit": 50}, timeout=10).json()
        if not isinstance(res, list): return None
        df = pd.DataFrame(res, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        
        if df is None or df.empty: return None
        df.set_index('time', inplace=True)
        for col in ['open', 'high', 'low', 'close', 'volume']: df[col] = df[col].astype(float)

        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        df['rsi'] = 100 - (100 / (1 + rs))

        mc = mpf.make_marketcolors(up='#26a69a', down='#ef5350', edge='inherit', wick='inherit', volume='inherit')
        s = mpf.make_mpf_style(marketcolors=mc, facecolor='#131722', figcolor='#131722', edgecolor='#131722', gridcolor='#2a2e39', gridstyle='-', y_on_right=True, rc={'font.size': 9, 'axes.labelcolor': 'white', 'xtick.color': 'white', 'ytick.color': 'white'})
        apds = [mpf.make_addplot(df['rsi'], panel=2, color='#b2b5be', ylabel='RSI', ylim=(0, 100))]

        buf = io.BytesIO()
        mpf.plot(df, type='candle', style=s, volume=True, addplot=apds, panel_ratios=(6, 2, 2), savefig=dict(fname=buf, format='png', dpi=120, bbox_inches='tight', facecolor='#131722'))
        buf.seek(0)
        return buf
    except Exception: return None

# ================== دوال الفحص (Binance فقط) ==================

def check_binance_single(symbol, vol_24h):
    try:
        res = session.get(f"{BINANCE_BASE}/klines", params={"symbol": symbol, "interval": "5m", "limit": 1}, timeout=8).json()
        if not isinstance(res, list) or len(res) == 0: return None
        current = res[0] 
        open_p, close_p, quote_vol_5m = float(current[1]), float(current[4]), float(current[7])
        taker_buy_vol = float(current[10]) 
        
        if close_p <= 0 or vol_24h <= 0 or quote_vol_5m < MIN_5M_VOLUME: return None
        
        base_vol = quote_vol_5m / close_p
        taker_sell_vol = quote_vol_5m - taker_buy_vol
        price_change = ((close_p - open_p) / open_p) * 100
        anomaly_percent = (quote_vol_5m / vol_24h) * 100
        clean_sym = symbol.replace("USDT", "")

        if abs(price_change) > MAX_PRICE_CHANGE: return None

        if anomaly_percent >= ANOMALY_THRESHOLD:
            icon = "🟢" if price_change >= 0 else "🔴"
            activity = "Buying" if price_change >= 0 else "Selling"
            verb = "bought" if price_change >= 0 else "sold"
            return {"exchange": "Binance", "symbol": symbol, "text": 
                f"{clean_sym}/USDT [Binance]\n"
                f"Big Whales {activity} Activity {icon}\n"
                f"{base_vol:,.2f} {clean_sym} have been {verb}\n"
                f"💰 Price: {format_price(close_p)} USDT ({price_change:+.2f}%)\n"
                f"📊 Order Size: {quote_vol_5m/1000:,.2f}K USDT ({anomaly_percent:.2f}%)\n"
                f"🛒 Buyers: {taker_buy_vol/1000:,.2f}K USDT\n"
                f"💼 Sellers: {taker_sell_vol/1000:,.2f}K USDT\n"
                f"⏳ Duration: 5 minutes\n"
                f"📈 24h Vol: {vol_24h/1000000:,.2f}M USDT"}
    except Exception: pass
    return None

def scan_all_binance():
    try:
        res = session.get(f"{BINANCE_BASE}/ticker/24hr", timeout=12).json()
        if not isinstance(res, list): return
        tickers = {item['symbol']: float(item['quoteVolume']) for item in res if item['symbol'].endswith('USDT') and float(item['quoteVolume']) > MIN_24H_VOLUME}
    except Exception: return
        
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = {executor.submit(check_binance_single, sym, vol): sym for sym, vol in tickers.items()}
        for future in as_completed(futures):
            result = future.result()
            if result: yield result # 🔴 يرجع الإشارة فوراً بمجرد اكتشافها

# ================== التشغيل الرئيسي ==================
def main():
    print("🟡 بدء صائد الحيتان (منصة Binance فقط)...")
    cache = load_cache()
    now = datetime.utcnow()
    
    # المولد الخاص بـ Binance فقط
    scanner = scan_all_binance()
    
    found_count = 0
    
    for alert in scanner:
        key = f"{alert['exchange']}_{alert['symbol']}"
        
        if key in cache:
            last_time = datetime.fromisoformat(cache[key])
            if now - last_time < timedelta(minutes=COOLDOWN_MINUTES): continue 
        
        found_count += 1
        print(f"📈 [{found_count}] اصطياد فوري: {alert['exchange']} | {alert['symbol']}")
        
        # توليد الصورة وإرسالها فوراً
        chart_image = generate_chart_image(alert['symbol'])
        for chat_id in CHAT_IDS:
            if chart_image: send_telegram_photo(chart_image, alert['text'], chat_id)
            else: send_telegram(alert['text'])
        
        # حفظ في الذاكرة فوراً
        cache[key] = now.isoformat() 
        save_cache(cache)

    if found_count == 0:
        print("ℹ️ لا توجد إشارات جديدة في Binance حالياً.")
        if EVENT_NAME == "workflow_dispatch":
            send_telegram("✅ <b>صائد الحيتان (Binance) يعمل!</b>\nالسوق هادئ حالياً.")
    else:
        print(f"✅ انتهى التشغيل. تم إرسال {found_count} إشارة من Binance.")

if __name__ == "__main__":
    main()

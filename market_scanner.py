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
session.headers.update({"User-Agent": "Mozilla/5.0 WhaleSniperBot/10.0"})

TG_BASE      = "https://api.telegram.org/bot"
OKX_BASE     = "https://www.okx.com"
KUCOIN_BASE  = "https://api.kucoin.com"
BYBIT_BASE   = "https://api.bybit.com"
BINANCE_BASE = "https://data-api.binance.vision/api/v3"

# ⚙️ الإعدادات (تمت إضافة فلاتر دقيقة)
ANOMALY_THRESHOLD = 2.5       # نسبة الشذوذ (2.5% من حجم اليوم)
COOLDOWN_MINUTES = 30         # وقت الانتظار قبل تكرار نفس العملة
MIN_24H_VOLUME = 500000       # الحد الأدنى لحجم تداول العملة في 24 ساعة (500 ألف دولار)
MIN_5M_VOLUME = 20000         # الحد الأدنى لسيولة 5 دقائق (20 ألف دولار)
MAX_PRICE_CHANGE = 15.0       # تجاهل الحركات الوهمية فوق 15% في 5 دقائق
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

def generate_chart_image(exchange, symbol):
    try:
        df = None
        if exchange == "Binance":
            res = session.get(f"{BINANCE_BASE}/klines", params={"symbol": symbol, "interval": "5m", "limit": 50}, timeout=10).json()
            if not isinstance(res, list): return None
            df = pd.DataFrame(res, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
            df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        elif exchange == "KuCoin":
            res = session.get(f"{KUCOIN_BASE}/api/v1/market/candles", params={"type": "5min", "symbol": symbol}, timeout=10).json()
            data = res.get("data", [])
            if not isinstance(data, list): return None
            df = pd.DataFrame(data, columns=['time', 'open', 'close', 'high', 'low', 'volume', 'turnover'])
            df = df.iloc[::-1]
            df['time'] = pd.to_datetime(df['time'].astype(int), unit='s')
        elif exchange == "OKX":
            res = session.get(f"{OKX_BASE}/api/v5/market/candles", params={"instId": symbol, "bar": "5m", "limit": 50}, timeout=10).json()
            data = res.get("data", [])
            if not isinstance(data, list): return None
            df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'vol', 'volCcy', 'volCcyQuote', 'confirm'])
            df = df.iloc[::-1] 
            df['volume'] = df['vol']
            df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
        elif exchange == "Bybit":
            res = session.get(f"{BYBIT_BASE}/v5/market/kline", params={"category": "linear", "symbol": symbol, "interval": "5", "limit": 50}, timeout=10).json()
            data = res.get("result", {}).get("list", [])
            if not isinstance(data, list): return None
            df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'turnover'])
            df = df.iloc[::-1]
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

# ================== Binance ==================
def check_binance_single(symbol, vol_24h):
    try:
        res = session.get(f"{BINANCE_BASE}/klines", params={"symbol": symbol, "interval": "5m", "limit": 1}, timeout=8).json()
        if not isinstance(res, list) or len(res) == 0: return None
        current = res[0] 
        open_p = float(current[1])
        close_p = float(current[4])
        quote_vol_5m = float(current[7]) 
        taker_buy_vol = float(current[10]) 
        
        if close_p <= 0 or vol_24h <= 0 or quote_vol_5m < MIN_5M_VOLUME: return None
        
        base_vol = quote_vol_5m / close_p
        taker_sell_vol = quote_vol_5m - taker_buy_vol
        price_change = ((close_p - open_p) / open_p) * 100
        anomaly_percent = (quote_vol_5m / vol_24h) * 100
        clean_sym = symbol.replace("USDT", "")

        # تجاهل التحركات الوهمية الكبيرة جداً (أكثر من 15%)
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
    except Exception as e: 
        print(f"Error Binance {symbol}: {e}")
    return None

def scan_all_binance():
    alerts = []
    try:
        res = session.get(f"{BINANCE_BASE}/ticker/24hr", timeout=12).json()
        if not isinstance(res, list): return alerts
        tickers = {item['symbol']: float(item['quoteVolume']) for item in res if item['symbol'].endswith('USDT') and float(item['quoteVolume']) > MIN_24H_VOLUME}
    except Exception as e: 
        print(f"Error fetching Binance tickers: {e}")
        return alerts
        
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = {executor.submit(check_binance_single, sym, vol): sym for sym, vol in tickers.items()}
        for future in as_completed(futures):
            if future.result(): alerts.append(future.result())
    return alerts

# ================== KuCoin ==================
def check_kucoin_single(symbol, vol_24h):
    try:
        res = session.get(f"{KUCOIN_BASE}/api/v1/market/candles", params={"type": "5min", "symbol": symbol}, timeout=8).json()
        candles = res.get("data", [])
        if not isinstance(candles, list) or len(candles) == 0: return None
        current = candles[0]
        open_p, close_p, quote_vol_5m = float(current[1]), float(current[2]), float(current[6])
        if close_p <= 0 or vol_24h <= 0 or quote_vol_5m < MIN_5M_VOLUME: return None
        
        base_vol = quote_vol_5m / close_p
        price_change = ((close_p - open_p) / open_p) * 100
        anomaly_percent = (quote_vol_5m / vol_24h) * 100
        clean_sym = symbol.replace("-USDT", "")

        if abs(price_change) > MAX_PRICE_CHANGE: return None

        if anomaly_percent >= ANOMALY_THRESHOLD:
            icon = "🟢" if price_change >= 0 else "🔴"
            activity = "Buying" if price_change >= 0 else "Selling"
            verb = "bought" if price_change >= 0 else "sold"
            return {"exchange": "KuCoin", "symbol": symbol, "text": f"{clean_sym}/USDT [KuCoin]\nBig Whales {activity} Activity {icon}\n{base_vol:,.2f} {clean_sym} have been {verb}\n💰 Price: {format_price(close_p)} USDT ({price_change:+.2f}%)\n📊 Order Size: {quote_vol_5m/1000:,.2f}K USDT ({anomaly_percent:.2f}%)\n⏳ Duration: 5 minutes\n📈 24h Vol: {vol_24h/1000000:,.2f}M USDT"}
    except Exception: pass
    return None

def scan_all_kucoin():
    alerts = []
    try:
        res = session.get(f"{KUCOIN_BASE}/api/v1/market/allTickers", timeout=12).json()
        tickers = {item['symbol']: float(item['volValue']) for item in res.get("data", {}).get("ticker", []) if item['symbol'].endswith('-USDT') and float(item['volValue']) > MIN_24H_VOLUME}
    except Exception: return alerts
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = {executor.submit(check_kucoin_single, sym, vol): sym for sym, vol in tickers.items()}
        for future in as_completed(futures):
            if future.result(): alerts.append(future.result())
    return alerts

# ================== OKX ==================
def check_okx_single(symbol, vol_24h):
    try:
        res = session.get(f"{OKX_BASE}/api/v5/market/candles", params={"instId": symbol, "bar": "5m", "limit": 1}, timeout=8).json()
        candles = res.get("data", [])
        if not isinstance(candles, list) or len(candles) == 0: return None
        current = candles[0]
        open_p, close_p, quote_vol_5m = float(current[1]), float(current[4]), float(current[7])
        if close_p <= 0 or vol_24h <= 0 or quote_vol_5m < MIN_5M_VOLUME: return None
        
        base_vol = quote_vol_5m / close_p
        price_change = ((close_p - open_p) / open_p) * 100
        anomaly_percent = (quote_vol_5m / vol_24h) * 100
        ccy = symbol.split("-")[0]

        if abs(price_change) > MAX_PRICE_CHANGE: return None

        if anomaly_percent >= ANOMALY_THRESHOLD:
            icon = "🟢" if price_change >= 0 else "🔴"
            activity = "Buying" if price_change >= 0 else "Selling"
            verb = "bought" if price_change >= 0 else "sold"
            return {"exchange": "OKX", "symbol": symbol, "text": f"{ccy}/USDT [OKX]\nBig Whales {activity} Activity {icon}\n{base_vol:,.2f} {ccy} have been {verb}\n💰 Price: {format_price(close_p)} USDT ({price_change:+.2f}%)\n📊 Order Size: {quote_vol_5m/1000:,.2f}K USDT ({anomaly_percent:.2f}%)\n⏳ Duration: 5 minutes\n📈 24h Vol: {vol_24h/1000000:,.2f}M USDT"}
    except Exception: pass
    return None

def scan_all_okx():
    alerts = []
    try:
        res = session.get(f"{OKX_BASE}/api/v5/market/tickers", params={"instType": "SWAP"}, timeout=12).json()
        tickers = {item.get("instId"): float(item.get("volCcy24h", 0)) * float(item.get("last", 0)) for item in res.get("data", []) if item.get("instId").endswith("-USDT-SWAP") and float(item.get("volCcy24h", 0)) * float(item.get("last", 0)) > MIN_24H_VOLUME}
    except Exception: return alerts
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = {executor.submit(check_okx_single, sym, vol): sym for sym, vol in tickers.items()}
        for future in as_completed(futures):
            if future.result(): alerts.append(future.result())
    return alerts

# ================== Bybit ==================
def check_bybit_single(symbol, vol_24h):
    try:
        response = session.get(f"{BYBIT_BASE}/v5/market/kline", params={"category": "linear", "symbol": symbol, "interval": "5", "limit": 1}, timeout=8)
        if response.status_code != 200: return None
        data = response.json().get("result", {}).get("list", [])
        if len(data) == 0: return None
        current = data[0] 
        open_p, close_p, quote_vol_5m = float(current[1]), float(current[4]), float(current[6])
        if close_p <= 0 or vol_24h <= 0 or quote_vol_5m < MIN_5M_VOLUME: return None
        
        base_vol = quote_vol_5m / close_p
        price_change = ((close_p - open_p) / open_p) * 100
        anomaly_percent = (quote_vol_5m / vol_24h) * 100
        clean_sym = symbol.replace("USDT", "")

        if abs(price_change) > MAX_PRICE_CHANGE: return None

        if anomaly_percent >= ANOMALY_THRESHOLD:
            icon = "🟢" if price_change >= 0 else "🔴"
            activity = "Buying" if price_change >= 0 else "Selling"
            verb = "bought" if price_change >= 0 else "sold"
            return {"exchange": "Bybit", "symbol": symbol, "text": f"{clean_sym}/USDT [Bybit]\nBig Whales {activity} Activity {icon}\n{base_vol:,.2f} {clean_sym} have been {verb}\n💰 Price: {format_price(close_p)} USDT ({price_change:+.2f}%)\n📊 Order Size: {quote_vol_5m/1000:,.2f}K USDT ({anomaly_percent:.2f}%)\n⏳ Duration: 5 minutes\n📈 24h Vol: {vol_24h/1000000:,.2f}M USDT"}
    except Exception: pass
    return None

def scan_all_bybit():
    alerts = []
    try:
        response = session.get(f"{BYBIT_BASE}/v5/market/tickers", params={"category": "linear"}, timeout=12)
        if response.status_code != 200: return alerts
        tickers = {item.get("symbol"): float(item.get("turnover24h", 0)) for item in response.json().get("result", {}).get("list", []) if item.get("symbol").endswith("USDT") and float(item.get("turnover24h", 0)) > MIN_24H_VOLUME}
    except Exception: return alerts
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(check_bybit_single, sym, vol): sym for sym, vol in tickers.items()}
        for future in as_completed(futures):
            if future.result(): alerts.append(future.result())
    return alerts

# ================== Main ==================
def main():
    print("🐋 بدء صائد الحيتان (نسخة الدقة العالية)...")
    cache = load_cache()
    now = datetime.utcnow()
    all_alerts = scan_all_okx() + scan_all_kucoin() + scan_all_bybit() + scan_all_binance()
    
    filtered_alerts = []
    if all_alerts:
        for alert in all_alerts:
            key = f"{alert['exchange']}_{alert['symbol']}"
            if key in cache:
                last_time = datetime.fromisoformat(cache[key])
                if now - last_time < timedelta(minutes=COOLDOWN_MINUTES): continue 
            filtered_alerts.append(alert)
            cache[key] = now.isoformat() 

    if filtered_alerts:
        print(f"🚨 تم رصد {len(filtered_alerts)} شذوذ. جاري إرسال الصور...")
        for alert in filtered_alerts:
            chart_image = generate_chart_image(alert['exchange'], alert['symbol'])
            for chat_id in CHAT_IDS:
                if chart_image: send_telegram_photo(chart_image, alert['text'], chat_id)
                else: send_telegram(alert['text'])
        save_cache(cache)
    else:
        print("ℹ️ لا توجد إشارات جديدة.")
        if EVENT_NAME == "workflow_dispatch":
            send_telegram("✅ <b>صائد الحيتان يعمل!</b>\nالسوق هادئ حالياً.")

if __name__ == "__main__":
    main()

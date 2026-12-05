import os
import json
import time
import io
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import pandas as pd
import mplfinance as mpf

# ==========================================
# ⚙️ 1. الإعدادات المركزية (Central Config)
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "unified_cache.json"

BINANCE_SPOT = "https://data-api.binance.vision"
BINANCE_FUTURES = "https://fapi.binance.com"

BTC_VOL_THRESHOLD = 1_000_000     
BTC_CHANGE_THRESHOLD = 0.1        
SPOT_VOL_THRESHOLD = 20_000       
SPOT_MULTIPLIER = 2.5             
FLOW_VOL_THRESHOLD = 150_000      
MIN_24H_VOLUME = 1_000_000        

COOLDOWN_BTC = 900       
COOLDOWN_SPOT = 1800     
COOLDOWN_FLOW = 600      

# القائمة السوداء للعملات المستقرة المعروفة
STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 UnifiedScanner/3.1 (Enterprise)"})

# ==========================================
# 🛠️ 2. الدوال المساعدة (Utilities)
# ==========================================
def log(message, level="INFO"):
    icons = {"INFO": "ℹ️", "SUCCESS": "✅", "WARNING": "⚠️", "ERROR": "❌", "SCAN": "🔍", "SEND": "📤"}
    icon = icons.get(level, "🔹")
    print(f"{icon} [{datetime.utcnow().strftime('%H:%M:%S')}] {message}")

def safe_request(url, params=None, timeout=10, retries=2):
    for attempt in range(retries + 1):
        try:
            res = session.get(url, params=params, timeout=timeout)
            if res.status_code == 200: return res.json()
            elif res.status_code == 429: 
                log(f"تجاوز حد الطلبات، انتظار 5 ثوانٍ...", "WARNING")
                time.sleep(5)
            elif res.status_code in [403, 451]: 
                log(f"الوصول مرفوض للرابط {url}", "ERROR")
                return None
        except Exception: pass
        time.sleep(1)
    return None

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f: return json.load(f)
        except: return {}
    return {}

def save_cache(cache):
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f: json.dump(cache, f, ensure_ascii=False, indent=2)
    except: pass

def format_money(amount):
    if amount >= 1_000_000_000: return f"${amount/1_000_000_000:.2f}B"
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def is_dead_or_stable(symbol, price, change_pct):
    """فلتر ذكي لاستبعاد العملات المستقرة والميتة (بدون استبعاد عملات الدولار)"""
    base = symbol.replace("USDT", "")
    
    # 1. استبعاد الأسماء المعروفة
    if base in STABLE_COINS: return True
    
    # 2. استبعاد أي اسم ينتهي بـ USD (مثل RLUSD) لأنه غالباً مستقر
    if base.endswith("USD") and base not in ["BTC", "ETH"]: return True
    
    # 3. استبعاد العملات الميتة (نسبة التغير اليومي شبه معدومة)
    if abs(change_pct) < 0.05: return True
    
    # 🔴 تم إزالة شرط السعر (0.95 - 1.05) لكي لا نستبعد عملات الدولار الحقيقية
    return False

def send_telegram_photo(image_buf, caption):
    if not BOT_TOKEN or not CHAT_IDS: return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    for cid in CHAT_IDS:
        try:
            image_buf.seek(0)
            files = {'photo': ('chart.png', image_buf, 'image/png')}
            res = session.post(url, data={"chat_id": cid, "caption": caption, "parse_mode": "HTML"}, files=files, timeout=15)
            if res.status_code == 429: time.sleep(res.json().get("parameters", {}).get("retry_after", 5))
        except: pass
        time.sleep(2)

def send_telegram_text(message):
    if not BOT_TOKEN or not CHAT_IDS: return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for cid in CHAT_IDS:
        try:
            res = session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
            if res.status_code == 429: time.sleep(res.json().get("parameters", {}).get("retry_after", 5))
        except: pass
        time.sleep(1)

def generate_chart(symbol):
    data = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "5m", "limit": 50})
    if not data: return None
    try:
        df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
        df['time'] = pd.to_datetime(df['time'].astype(int), unit='ms')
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
    except: return None

# ==========================================
# 🐋 3. وحدات الفحص (Scanners)
# ==========================================

def scan_btc(cache):
    now = time.time()
    if now - cache.get("BTC_RADAR", 0) < COOLDOWN_BTC: return

    data = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": "BTCUSDT", "interval": "1m", "limit": 5})
    if not data: return

    c = data[-2] 
    open_p, close_p, vol, taker_buy = float(c[1]), float(c[4]), float(c[7]), float(c[10])
    price_change = ((close_p - open_p) / open_p) * 100
    buy_pct = (taker_buy / vol) * 100 if vol > 0 else 50

    if vol > BTC_VOL_THRESHOLD and abs(price_change) >= BTC_CHANGE_THRESHOLD:
        icon = "🚀" if price_change > 0 else "🩸"
        title = "صعود سريع (Pump)" if price_change > 0 else "انهيار سريع (Dump)"
        msg = f"{icon} <b>{title} — BTC (1m)</b>\n━━━━━━━━━━━━━━━━━━\n💵 <b>السعر:</b> <code>${close_p:,.2f}</code> (<b>{price_change:+.2f}%</b>)\n🔥 <b>السيولة:</b> {format_money(vol)}\n📊 <b>المشترين:</b> {buy_pct:.1f}% | <b>البائعين:</b> {100-buy_pct:.1f}%"
        
        img = generate_chart("BTCUSDT")
        if img: send_telegram_photo(img, msg)
        else: send_telegram_text(msg)
        
        cache["BTC_RADAR"] = now
        save_cache(cache)

def fetch_derivatives(symbol):
    fr_data = safe_request(f"{BINANCE_FUTURES}/fapi/v1/premiumIndex", {"symbol": symbol})
    oi_data = safe_request(f"{BINANCE_FUTURES}/fapi/v1/openInterest", {"symbol": symbol})
    funding = float(fr_data.get("lastFundingRate", 0)) * 100 if fr_data else 0
    oi_val = float(oi_data['openInterest']) if oi_data and 'openInterest' in oi_data else 0
    return funding, oi_val

def scan_spot_breakout(cache):
    now = time.time()
    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers: return

    valid_tickers = []
    for t in tickers:
        if not t["symbol"].endswith("USDT"): continue
        price, change, vol = float(t["lastPrice"]), float(t["priceChangePercent"]), float(t["quoteVolume"])
        if vol < MIN_24H_VOLUME: continue
        if is_dead_or_stable(t["symbol"], price, change): continue
        valid_tickers.append(t)
        
    valid_tickers.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    top_100 = valid_tickers[:100]

    def check_symbol(t):
        sym = t["symbol"]
        if now - cache.get(f"SPOT_{sym}", 0) < COOLDOWN_SPOT: return None
        
        k1 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": sym, "interval": "1m", "limit": 20})
        k5 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": sym, "interval": "5m", "limit": 5})
        if not k1 or not k5: return None
        
        c1, prev = k1[-2], k1[:-2]
        vol = float(c1[7])
        if vol < SPOT_VOL_THRESHOLD: return None
        
        avg_vol = sum(float(x[7]) for x in prev) / len(prev)
        if avg_vol == 0 or (vol / avg_vol) < SPOT_MULTIPLIER: return None
        
        buy_pct = (float(c1[10]) / vol) * 100
        close_p = float(c1[4])
        highest, lowest = max(float(x[2]) for x in prev), min(float(x[3]) for x in prev)
        c5 = k5[-2]
        is_5m_green = float(c5[4]) >= float(c5[1])

        signal = None
        if close_p > highest and is_5m_green and buy_pct >= 55: signal = "BUY"
        elif close_p < lowest and not is_5m_green and (100-buy_pct) >= 55: signal = "SELL"
        
        if not signal: return None

        funding, oi_val = fetch_derivatives(sym)
        return {"sym": sym, "type": signal, "price": close_p, "vol": vol, "buy": buy_pct, "funding": funding, "oi_usd": oi_val * close_p}

    results = []
    with ThreadPoolExecutor(max_workers=15) as ex:
        for r in as_completed([ex.submit(check_symbol, t) for t in top_100]):
            if r.result(): results.append(r.result())

    for r in results:
        icon = "🚀" if r["type"] == "BUY" else "🩸"
        title = "اختراق حقيقي (BUY)" if r["type"] == "BUY" else "كسر حقيقي (SELL)"
        oi_text = format_money(r['oi_usd']) if r['oi_usd'] > 0 else "N/A"
        
        msg = f"{icon} <b>{title} • {r['sym']}</b>\n━━━━━━━━━━━━━━━━━━\n💵 <b>السعر:</b> <code>{r['price']}</code>\n⚡ <b>السيولة:</b> {format_money(r['vol'])}\n📊 <b>الشراء:</b> {r['buy']:.1f}% | <b>البيع:</b> {100-r['buy']:.1f}%\n📈 <b>الفاندنج:</b> {r['funding']:.3f}%\n💰 <b>OI:</b> {oi_text}"
        
        img = generate_chart(r["sym"])
        if img: send_telegram_photo(img, msg)
        else: send_telegram_text(msg)
        
        cache[f"SPOT_{r['sym']}"] = now
        save_cache(cache)

def scan_order_flow(cache):
    now = time.time()
    if now - cache.get("FLOW_RADAR", 0) < COOLDOWN_FLOW: return

    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers: return

    valid_tickers = []
    for x in tickers:
        if not x["symbol"].endswith("USDT"): continue
        price, change = float(x["lastPrice"]), float(x["priceChangePercent"])
        if not is_dead_or_stable(x["symbol"], price, change): valid_tickers.append(x)
        
    top_50 = [t["symbol"] for t in sorted(valid_tickers, key=lambda x: float(x["quoteVolume"]), reverse=True)[:50]]
    
    results = {}
    for sym in top_50:
        trades = safe_request(f"{BINANCE_SPOT}/api/v3/trades", {"symbol": sym, "limit": 200})
        if trades:
            buy = sum(float(t["qty"]) * float(t["price"]) for t in trades if not t["isBuyerMaker"])
            sell = sum(float(t["qty"]) * float(t["price"]) for t in trades if t["isBuyerMaker"])
            results[sym] = buy - sell
        time.sleep(0.05)

    sorted_res = sorted(results.items(), key=lambda x: abs(x[1]), reverse=True)[:3]
    sent = 0
    for sym, net in sorted_res:
        if abs(net) > FLOW_VOL_THRESHOLD:
            direction = "🟢 <b>دخول سيولة (Whale Buy)</b>" if net > 0 else "🔴 <b>خروج سيولة (Whale Sell)</b>"
            msg = f"{direction}\n\n🪙 <b>العملة:</b> {sym}\n💵 <b>صافي التدفق:</b> <code>{net:+,.0f}</code> USDT"
            send_telegram_text(msg)
            sent += 1

    if sent > 0:
        cache["FLOW_RADAR"] = now
        save_cache(cache)

# ==========================================
# 🚀 4. التشغيل الرئيسي (Main)
# ==========================================
def main():
    log("بدء الماسح الشامل (All-in-One) - النسخة الاحترافية", "INFO")
    cache = load_cache()
    
    scan_btc(cache)
    scan_spot_breakout(cache)
    scan_order_flow(cache)
    
    log("انتهى التشغيل بنجاح. جميع الأنظمة تعمل.", "SUCCESS")

if __name__ == "__main__":
    main()

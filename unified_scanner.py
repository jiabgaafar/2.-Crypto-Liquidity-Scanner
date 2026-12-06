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
# ⚙️ 1. الإعدادات المركزية
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "unified_cache.json"

BINANCE_SPOT = "https://data-api.binance.vision"
BINANCE_FUTURES = "https://fapi.binance.com"
BYBIT_BASE = "https://api.bybit.com"

# إعدادات البيتكوين (على 15 دقيقة لدخولك)
BTC_VOL_THRESHOLD = 5_000_000     # 5 مليون دولار لسيولة البيتكوين في 15 دقيقة
BTC_CHANGE_THRESHOLD = 0.3        # 0.3% حركة البيتكوين في 15 دقيقة

# إعدادات العملات (سبوت)
SPOT_VOL_THRESHOLD = 50_000       # 50 ألف دولار سيولة شمعة 15 دقيقة
SPOT_MULTIPLIER = 2.0             # ضعفين مقارنة بالمتوسط
FLOW_VOL_THRESHOLD = 150_000      # صافي تدفق 150 ألف دولار
MIN_24H_VOLUME = 1_000_000        # سيولة يومية مليون دولار

# فترات التهدئة (بالثواني)
COOLDOWN_BTC = 1800       # كولداون البيتكوين 30 دقيقة
COOLDOWN_SPOT = 3600      # كولداون العملات ساعة واحدة
COOLDOWN_FLOW = 900       # كولداون تدفق السيولة 15 دقيقة

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 TrendScanner/2.0"})

# ==========================================
# 🛠️ 2. الدوال المساعدة
# ==========================================
def log(message, level="INFO"):
    icons = {"INFO": "ℹ️", "SUCCESS": "✅", "WARNING": "⚠️", "ERROR": "❌", "SCAN": "🔍"}
    print(f"{icons.get(level, '🔹')} [{datetime.utcnow().strftime('%H:%M:%S')}] {message}")

def safe_request(url, params=None, timeout=10):
    try:
        res = session.get(url, params=params, timeout=timeout)
        if res.status_code == 200: return res.json()
        return None
    except: return None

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
    base = symbol.replace("USDT", "")
    if base in STABLE_COINS: return True
    if base.endswith("USD") and base not in ["BTC", "ETH"]: return True
    if abs(change_pct) < 0.05: return True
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

def generate_chart(symbol, interval="15m"):
    data = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": interval, "limit": 50})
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
# 🐋 3. وحدات الفحص
# ==========================================

def scan_btc(cache):
    now = time.time()
    if now - cache.get("BTC_RADAR", 0) < COOLDOWN_BTC: return

    log("فحص البيتكوين (15m)...", "SCAN")
    data = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": "BTCUSDT", "interval": "15m", "limit": 5})
    if not data: return

    c = data[-2] # الشمعة المغلقة
    open_p, close_p, vol, taker_buy = float(c[1]), float(c[4]), float(c[7]), float(c[10])
    price_change = ((close_p - open_p) / open_p) * 100
    buy_pct = (taker_buy / vol) * 100 if vol > 0 else 50

    if vol > BTC_VOL_THRESHOLD and abs(price_change) >= BTC_CHANGE_THRESHOLD:
        icon = "🚀" if price_change > 0 else "🩸"
        title = "صعود قوي (Pump)" if price_change > 0 else "هبوط قوي (Dump)"
        msg = f"{icon} <b>{title} — BTC (15m)</b>\n━━━━━━━━━━━━━━━━━━\n💵 <b>السعر:</b> <code>${close_p:,.2f}</code> (<b>{price_change:+.2f}%</b>)\n🔥 <b>السيولة:</b> {format_money(vol)}\n📊 <b>المشترين:</b> {buy_pct:.1f}% | <b>البائعين:</b> {100-buy_pct:.1f}%"
        
        img = generate_chart("BTCUSDT", "15m")
        if img: send_telegram_photo(img, msg)
        else: send_telegram_text(msg)
        
        cache["BTC_RADAR"] = now
        save_cache(cache)

def fetch_derivatives(symbol):
    """جلب الفاندنج و OI بنسق مزدوج (Bybit ثم Binance)"""
    funding, oi_val = 0.0, 0.0
    
    # 1. المحاولة عبر Bybit
    fr_res_bybit = safe_request(f"{BYBIT_BASE}/v5/market/funding/history", {"category": "linear", "symbol": symbol, "limit": 1})
    if fr_res_bybit and fr_res_bybit.get('result', {}).get('list'):
        funding = float(fr_res_bybit['result']['list'][0]['fundingRate']) * 100
        
    oi_res_bybit = safe_request(f"{BYBIT_BASE}/v5/market/open-interest", {"category": "linear", "symbol": symbol, "intervalTime": "15min", "limit": 1})
    if oi_res_bybit and oi_res_bybit.get('result', {}).get('list'):
        oi_val = float(oi_res_bybit['result']['list'][0]['openInterest'])

    # 2. إذا لم نجد البيانات، نستخدم Binance كخطة بديلة
    if funding == 0.0 or oi_val == 0.0:
        fr_res_binance = safe_request(f"{BINANCE_FUTURES}/fapi/v1/premiumIndex", {"symbol": symbol})
        if fr_res_binance: 
            funding = float(fr_res_binance.get("lastFundingRate", 0)) * 100
            
        oi_res_binance = safe_request(f"{BINANCE_FUTURES}/fapi/v1/openInterest", {"symbol": symbol})
        if oi_res_binance and 'openInterest' in oi_res_binance: 
            oi_val = float(oi_res_binance['openInterest'])
            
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
        
        # جلب الشموع (نأخذ شمعتين فقط للـ 4H و 1H لنعرف اتجاه الشمعة المغلقة السابقة)
        k4h = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": sym, "interval": "4h", "limit": 2})
        k1h = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": sym, "interval": "1h", "limit": 2})
        k15 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": sym, "interval": "15m", "limit": 20})
        
        if not k4h or not k1h or not k15: return None
        
        # 1. تحديد الاتجاه العام (نعتمد على الشمعة المغلقة [-2])
        trend_4h_bull = float(k4h[-2][4]) > float(k4h[-2][1])
        trend_1h_bull = float(k1h[-2][4]) > float(k1h[-2][1])
        
        trend_4h_bear = float(k4h[-2][4]) < float(k4h[-2][1])
        trend_1h_bear = float(k1h[-2][4]) < float(k1h[-2][1])

        # 2. تحليل الدخول (15m) على الشمعة المغلقة
        c15, prev15 = k15[-2], k15[:-2]
        vol = float(c15[7])
        if vol < SPOT_VOL_THRESHOLD: return None
        
        avg_vol = sum(float(x[7]) for x in prev15) / len(prev15)
        if avg_vol == 0 or (vol / avg_vol) < SPOT_MULTIPLIER: return None
        
        buy_pct = (float(c15[10]) / vol) * 100
        close_p = float(c15[4])
        highest = max(float(x[2]) for x in prev15)
        lowest = min(float(x[3]) for x in prev15)
        
        # 3. شروط الإشارة
        signal = None
        # شراء: 4H و 1H صاعدين + اختراق 15m + قوة شراء
        if trend_4h_bull and trend_1h_bull and close_p > highest and buy_pct >= 55:
            signal = "BUY"
        # بيع: 4H و 1H هابطين + كسر 15m + قوة بيع
        elif trend_4h_bear and trend_1h_bear and close_p < lowest and (100-buy_pct) >= 55:
            signal = "SELL"
            
        if not signal: return None

        funding, oi_val = fetch_derivatives(sym)
        return {"sym": sym, "type": signal, "price": close_p, "vol": vol, "buy": buy_pct, "funding": funding, "oi_usd": oi_val * close_p}

    results = []
    with ThreadPoolExecutor(max_workers=15) as ex:
        for r in as_completed([ex.submit(check_symbol, t) for t in top_100]):
            if r.result(): results.append(r.result())

    for r in results:
        icon = "🚀" if r["type"] == "BUY" else "🩸"
        title = "اختراق (BUY) مؤكد" if r["type"] == "BUY" else "كسر (SELL) مؤكد"
        
        # نسق عرض البيانات (احترافي)
        oi_text = format_money(r['oi_usd']) if r['oi_usd'] > 0 else "غير متوفر"
        funding_text = f"{r['funding']:.3f}%" if r['funding'] != 0.0 else "غير متوفر"
        trend_icon = "🟢 صاعد" if r["type"] == "BUY" else "🔴 هابط"
        
        msg = (
            f"{icon} <b>{title} • {r['sym']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📈 <b>الاتجاه (4H & 1H):</b> {trend_icon}\n"
            f"⏱️ <b>الدخول (15m):</b> <code>{r['price']}</code>\n"
            f"⚡ <b>السيولة:</b> {format_money(r['vol'])}\n"
            f"📊 <b>الشراء:</b> {r['buy']:.1f}% | <b>البيع:</b> {100-r['buy']:.1f}%\n"
            f"📈 <b>الفاندنج:</b> {funding_text}\n"
            f"💰 <b>OI:</b> {oi_text}"
        )
        
        img = generate_chart(r["sym"], "15m")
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
            msg = f"{direction}\n\n🪙 <b>العملة:</b> {sym}\n💵 <b>صافي التدفق:</b> <code>{net:+,.0f}</code> USDT\n💡 <i>تأكيد لحظي (Order Flow)</i>"
            send_telegram_text(msg)
            sent += 1

    if sent > 0:
        cache["FLOW_RADAR"] = now
        save_cache(cache)

# ==========================================
# 🚀 4. التشغيل الرئيسي
# ==========================================
def main():
    log("بدء قناص الاتجاه (Trend Follower) - نسخة 4H/1H", "INFO")
    cache = load_cache()
    
    scan_btc(cache)
    scan_spot_breakout(cache)
    scan_order_flow(cache)
    
    log("انتهى التشغيل بنجاح.", "SUCCESS")

if __name__ == "__main__":
    main()

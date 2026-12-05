import os
import json
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import pandas as pd
import mplfinance as mpf
import io

# ==========================================
# ⚙️ الإعدادات العامة
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "unified_cache.json"

# نطاقات Binance (السبوت والفوتشرز)
BINANCE_SPOT = "https://data-api.binance.vision"
BINANCE_FUTURES = "https://fapi.binance.com"
BYBIT_BASE = "https://api.bybit.com"

# 🔴 تم إضافة USD1 إلى قائمة العملات المستقرة المستبعدة
STABLE_COINS = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", "USD1"}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 UnifiedScanner/1.1"})

# ==========================================
# 🛠️ الدوال المساعدة
# ==========================================
def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f: return json.load(f)
        except: return {}
    return {}

def save_cache(cache):
    with open(CACHE_FILE, "w", encoding="utf-8") as f: json.dump(cache, f, ensure_ascii=False, indent=2)

def format_money(amount):
    if amount >= 1_000_000_000: return f"${amount/1_000_000_000:.2f}B"
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for chat_id in CHAT_IDS:
        try:
            res = session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
            if res.status_code == 429:
                time.sleep(res.json().get("parameters", {}).get("retry_after", 5))
                session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
        except Exception as e:
            print(f"❌ خطأ إرسال: {e}")
        time.sleep(1.5)

def send_telegram_photo(photo_buf, caption, chat_id):
    photo_buf.seek(0)
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    files = {'photo': ('chart.png', photo_buf, 'image/png')}
    try:
        res = session.post(url, data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}, files=files, timeout=15)
        if res.status_code == 429:
            time.sleep(res.json().get("parameters", {}).get("retry_after", 5))
            photo_buf.seek(0)
            session.post(url, data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}, files=files, timeout=15)
    except: pass
    time.sleep(2)

def generate_chart(symbol):
    try:
        res = session.get(f"{BINANCE_SPOT}/api/v3/klines", params={"symbol": symbol, "interval": "5m", "limit": 50}, timeout=10).json()
        if not isinstance(res, list): return None
        df = pd.DataFrame(res, columns=['time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'])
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
# 1️⃣ رادار البيتكوين (BTC)
# ==========================================
def scan_btc(cache):
    now = time.time()
    if now - cache.get("BTC_RADAR", 0) < 900: return # كولداون 15 دقيقة

    try:
        res = session.get(f"{BINANCE_SPOT}/api/v3/klines", params={"symbol": "BTCUSDT", "interval": "1m", "limit": 5}, timeout=8).json()
        c = res[-2]
        open_p, close_p, vol, taker_buy = float(c[1]), float(c[4]), float(c[7]), float(c[10])
        
        price_change = ((close_p - open_p) / open_p) * 100
        buy_pct = (taker_buy / vol) * 100 if vol > 0 else 50

        if vol > 1_000_000 and abs(price_change) >= 0.1:
            icon = "🚀" if price_change > 0 else "🩸"
            title = "صعود سريع" if price_change > 0 else "انهيار سريع"
            msg = f"{icon} <b>{title} — BTC (1m)</b>\n💵 السعر: <code>${close_p:,.2f}</code> (<b>{price_change:+.2f}%</b>)\n🔥 السيولة: <b>{format_money(vol)}</b>\n🟢 مشترين: {buy_pct:.1f}% | 🔴 بائعين: {100-buy_pct:.1f}%"
            
            img = generate_chart("BTCUSDT")
            for cid in CHAT_IDS:
                if img: send_telegram_photo(img, msg, cid)
                else: send_telegram(msg)
            
            cache["BTC_RADAR"] = now
            save_cache(cache)
    except: pass

# ==========================================
# 2️⃣ رادار اختراق السبوت (Spot Breakout + OI)
# ==========================================
def scan_spot_breakout(cache):
    now = time.time()
    try:
        res = session.get(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15).json()
        # تصفية العملات المستقرة (بما فيها USD1 الآن)
        tickers = [t for t in res if t["symbol"].endswith("USDT") and float(t["quoteVolume"]) > 1_000_000 and t["symbol"].replace("USDT","") not in STABLE_COINS]
        tickers.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
        top_100 = tickers[:100]
    except: return

    def check_symbol(t):
        sym = t["symbol"]
        if now - cache.get(f"SPOT_{sym}", 0) < 1800: return None # كولداون 30 دقيقة
        try:
            k1 = session.get(f"{BINANCE_SPOT}/api/v3/klines", params={"symbol": sym, "interval": "1m", "limit": 20}, timeout=5).json()
            k5 = session.get(f"{BINANCE_SPOT}/api/v3/klines", params={"symbol": sym, "interval": "5m", "limit": 5}, timeout=5).json()
            
            c1, prev = k1[-2], k1[:-2]
            vol = float(c1[7])
            if vol < 20_000: return None
            
            avg_vol = sum(float(x[7]) for x in prev) / len(prev)
            if avg_vol == 0: avg_vol = 1
            if (vol / avg_vol) < 2.5: return None # انفجار سيولة
            
            buy_pct = (float(c1[10]) / vol) * 100
            close_p = float(c1[4])
            highest = max(float(x[2]) for x in prev)
            lowest = min(float(x[3]) for x in prev)
            
            c5 = k5[-2]
            is_5m_green = float(c5[4]) >= float(c5[1])

            signal = None
            if close_p > highest and is_5m_green and buy_pct >= 55: signal = "BUY"
            elif close_p < lowest and not is_5m_green and (100-buy_pct) >= 55: signal = "SELL"

            if not signal: return None

            # جلب OI
            fr = session.get(f"{BINANCE_FUTURES}/fapi/v1/premiumIndex", params={"symbol": sym}, timeout=3).json()
            funding = float(fr.get("lastFundingRate", 0)) * 100
            oi = session.get(f"{BINANCE_FUTURES}/fapi/v1/openInterest", params={"symbol": sym}, timeout=3).json()
            oi_val = float(oi.get("openInterest", 0)) * close_p

            return {"sym": sym, "type": signal, "price": close_p, "vol": vol, "buy": buy_pct, "funding": funding, "oi": oi_val}
        except: return None

    results = []
    with ThreadPoolExecutor(max_workers=15) as ex:
        for r in as_completed([ex.submit(check_symbol, t) for t in top_100]):
            if r.result(): results.append(r.result())

    for r in results:
        icon = "🚀" if r["type"] == "BUY" else "🩸"
        title = "اختراق (BUY) مؤكد" if r["type"] == "BUY" else "كسر (SELL) مؤكد"
        msg = (f"{icon} <b>{title} • {r['sym']}</b>\n"
               f"━━━━━━━━━━━━━━━━━━\n"
               f"💵 السعر: <b>{r['price']}</b>\n"
               f"⚡ السيولة: <b>{format_money(r['vol'])}</b>\n"
               f"📊 الشراء: {r['buy']:.1f}% | البيع: {100-r['buy']:.1f}%\n"
               f"📈 الفاندنج: {r['funding']:.3f}%\n"
               f"💰 OI: {format_money(r['oi'])}")
        
        img = generate_chart(r["sym"])
        for cid in CHAT_IDS:
            if img: send_telegram_photo(img, msg, cid)
            else: send_telegram(msg)
        
        cache[f"SPOT_{r['sym']}"] = now
        save_cache(cache)

# ==========================================
# 3️⃣ رادار تدفق السيولة (Order Flow)
# ==========================================
def scan_order_flow(cache):
    now = time.time()
    if now - cache.get("FLOW_RADAR", 0) < 600: return # كولداون 10 دقائق

    try:
        tickers = session.get(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15).json()
        # تصفية العملات المستقرة هنا أيضاً
        valid_tickers = [x for x in tickers if x["symbol"].endswith("USDT") and x["symbol"].replace("USDT","") not in STABLE_COINS]
        top_50 = [t["symbol"] for t in sorted(valid_tickers, key=lambda x: float(x["quoteVolume"]), reverse=True)[:50]]
    except: return

    results = {}
    for sym in top_50:
        try:
            trades = session.get(f"{BINANCE_SPOT}/api/v3/trades", params={"symbol": sym, "limit": 200}, timeout=5).json()
            buy = sum(float(t["qty"]) * float(t["price"]) for t in trades if not t["isBuyerMaker"])
            sell = sum(float(t["qty"]) * float(t["price"]) for t in trades if t["isBuyerMaker"])
            results[sym] = buy - sell
        except: pass
        time.sleep(0.05)

    sorted_res = sorted(results.items(), key=lambda x: abs(x[1]), reverse=True)[:3]
    sent = 0
    for sym, net in sorted_res:
        if abs(net) > 150_000:
            direction = "🟢 <b>دخول سيولة</b>" if net > 0 else "🔴 <b>خروج سيولة</b>"
            msg = f"{direction} على <b>{sym}</b>\nصافي التدفق: <code>{net:+,.0f}</code> USDT"
            send_telegram(msg)
            sent += 1

    if sent > 0:
        cache["FLOW_RADAR"] = now
        save_cache(cache)

# ==========================================
# 🚀 التشغيل الرئيسي
# ==========================================
def main():
    print("🌍 بدء الماسح الشامل (All-in-One)...")
    cache = load_cache()
    
    print("1️⃣ فحص البيتكوين...")
    scan_btc(cache)
    
    print("2️⃣ فحص اختراقات السبوت...")
    scan_spot_breakout(cache)
    
    print("3️⃣ فحص تدفق الصفقات (Order Flow)...")
    scan_order_flow(cache)

    print("✅ انتهى التشغيل بنجاح.")

if __name__ == "__main__":
    main()

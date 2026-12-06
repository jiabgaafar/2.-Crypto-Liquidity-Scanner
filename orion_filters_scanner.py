import os
import time
import requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

BINANCE_SPOT = "https://data-api.binance.vision"
BYBIT_BASE = "https://api.bybit.com"
OKX_BASE = "https://www.okx.com"
BINANCE_FUTURES = "https://fapi.binance.com"

# ⚙️ الشروط الصارمة (كما طلبت بالضبط)
MIN_VOL_1H = 500_000          # سيولة الساعة >= 500 ألف
MIN_OI_CHG = 1.0              # تغير OI >= 1%
MIN_TRD_15M = 1000            # عدد الصفقات >= 1000
MIN_RVOL = 1.0                # السيولة النسبية >= 1x
MIN_24H_VOLUME = 1_000_000    # فلتر مبدئي للسوق

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 EarlyBreakout/4.0"})

def safe_request(url, params=None, timeout=8):
    try:
        res = session.get(url, params=params, timeout=timeout)
        if res.status_code == 200: return res.json()
        return None
    except: return None

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for cid in CHAT_IDS:
        try:
            session.post(url, json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
        except: pass
        time.sleep(1)

def format_money(amount):
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def get_oi_change(symbol):
    """جلب OI بنظام احتياطي: Binance أولاً، ثم Bybit، ثم OKX"""
    base = symbol.replace("USDT", "")

    # 1. المحاولة عبر Binance Futures (المصدر الأصلي لبيانات TradingView)
    try:
        res = safe_request(f"{BINANCE_FUTURES}/futures/data/openInterestHist", {"symbol": symbol, "period": "15m", "limit": 2})
        if res and isinstance(res, list) and len(res) >= 2:
            new_oi = float(res[-1]['sumOpenInterest'])
            old_oi = float(res[-2]['sumOpenInterest'])
            if old_oi > 0:
                return ((new_oi - old_oi) / old_oi) * 100
    except: pass

    # 2. المحاولة عبر Bybit
    try:
        res = safe_request(f"{BYBIT_BASE}/v5/market/open-interest", {"category": "linear", "symbol": symbol, "intervalTime": "15min", "limit": 2})
        if res and res.get('result', {}).get('list'):
            data = res['result']['list']
            if len(data) >= 2:
                new_oi = float(data[0]['openInterest'])
                old_oi = float(data[1]['openInterest'])
                if old_oi > 0:
                    return ((new_oi - old_oi) / old_oi) * 100
    except: pass

    # 3. المحاولة عبر OKX
    try:
        res = safe_request(f"{OKX_BASE}/api/v5/rubik/stat/contracts/open-interest-volume", {"ccy": base, "period": "15m"})
        if res and res.get('code') == '0':
            data = res.get('data', [])
            if len(data) >= 2:
                new_oi = float(data[0][1])
                old_oi = float(data[1][1])
                if old_oi > 0:
                    return ((new_oi - old_oi) / old_oi) * 100
    except: pass

    return 0.0

def scan_symbol(symbol):
    try:
        k15 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "15m", "limit": 20})
        if not k15: return None
        
        k1h = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "1h", "limit": 2})
        if not k1h: return None

        c15 = k15[-2]
        open_p = float(c15[1])
        close_p = float(c15[4])
        vol_15m = float(c15[7])
        trd_15m = int(c15[8])
        
        c1h = k1h[-2]
        vol_1h = float(c1h[7])
        trd_1h = int(c1h[8])

        avg_vol_15m = sum(float(x[7]) for x in k15[:-2]) / 19
        rvol = vol_15m / avg_vol_15m if avg_vol_15m > 0 else 0

        oi_chg = get_oi_change(symbol)

        # طباعة المراقبة
        if vol_1h > 300_000 and trd_15m > 500 and rvol > 0.8:
            print(f"👀 مراقبة: {symbol} | VOL1H: {format_money(vol_1h)} | TRD: {trd_15m} | RVOL: {rvol:.1f}x | OI: {oi_chg:.2f}%")

        # الفلترة
        if vol_1h < MIN_VOL_1H: return None
        if trd_15m < MIN_TRD_15M: return None
        if rvol < MIN_RVOL: return None

        # تحديد الإشارة
        signal_type = None
        if close_p > open_p and oi_chg >= MIN_OI_CHG:
            signal_type = "BUY"
        elif close_p < open_p and abs(oi_chg) >= MIN_OI_CHG:
            signal_type = "SELL"

        if not signal_type: return None

        return {
            "sym": symbol,
            "type": signal_type,
            "price": close_p,
            "vol_1h": vol_1h,
            "oi_chg": oi_chg,
            "trd_15m": trd_15m,
            "trd_1h": trd_1h,
            "rvol": rvol
        }
    except: return None

def main():
    print("🎯 بدء قناص الاختراق المبكر (صعود وهبوط - بيانات OI محسنة)...")
    
    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers: return

    valid_tickers = []
    for t in tickers:
        if not t["symbol"].endswith("USDT"): continue
        base = t["symbol"].replace("USDT", "")
        if base in STABLE_COINS: continue
        if float(t["quoteVolume"]) < MIN_24H_VOLUME: continue
        valid_tickers.append(t)

    valid_tickers.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    top_symbols = [t["symbol"] for t in valid_tickers]

    print(f"🔍 جاري فحص {len(top_symbols)} عملة (السوق بالكامل) بحثاً عن الفرص...")
    results = []

    with ThreadPoolExecutor(max_workers=10) as ex:
        for res in as_completed([ex.submit(scan_symbol, s) for s in top_symbols]):
            if res.result(): results.append(res.result())

    results.sort(key=lambda x: abs(x['oi_chg']), reverse=True)

    alerts_sent = 0
    for r in results:
        if r['type'] == "BUY":
            icon = "🚀"
            title = "اصطياد بداية صعود (Early Pump)"
            color = "🟢"
        else:
            icon = "🩸"
            title = "اصطياد بداية هبوط (Early Dump)"
            color = "🔴"

        msg = (
            f"{icon} <b>{title} • {r['sym']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"💵 <b>السعر:</b> <code>{r['price']}</code>\n"
            f"📊 <b>سيولة الساعة:</b> {format_money(r['vol_1h'])}\n"
            f"📈 <b>تغير العقود (OI):</b> {color} {r['oi_chg']:+.2f}%\n"
            f"🔥 <b>السيولة النسبية (RVOL):</b> {r['rvol']:.2f}x\n"
            f"🔢 <b>الصفقات (15m):</b> {r['trd_15m']:,} صفقة\n"
            f"🕒 <b>الصفقات (1H):</b> {r['trd_1h']:,} صفقة"
        )
        send_telegram(msg)
        alerts_sent += 1
        time.sleep(2)

    if alerts_sent == 0:
        print("ℹ️ لا توجد عملات تطابق الشروط الخمسة حالياً.")
        if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
            send_telegram("✅ <b>قناص الاختراق المبكر يعمل!</b>\nتم فحص السوق بالكامل، ولا توجد فرص حالياً.")

    print(f"✅ انتهى التشغيل. تم فحص {len(top_symbols)} عملة. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

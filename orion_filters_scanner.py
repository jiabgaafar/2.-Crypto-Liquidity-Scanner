import os
import time
import requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

BINANCE_SPOT = "https://data-api.binance.vision"
OKX_BASE = "https://www.okx.com"

# ⚙️ الشروط (تم إلغاء شرط الـ OI من الفلترة الأساسية)
MIN_VOL_1H = 500_000          
MIN_TRD_15M = 1000            
MIN_RVOL = 1.0                
MIN_24H_VOLUME = 1_000_000    

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 EarlyBreakout/9.0"})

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

def get_oi_info(symbol):
    """جلب OI كـ (معلومة). يحاول 5m، ثم 1H، وإذا فشل يرجع غير متوفر"""
    base = symbol.replace("USDT", "")
    
    # 1. محاولة جلب OI على فريم 5 دقائق
    try:
        url = f"{OKX_BASE}/api/v5/rubik/stat/contracts/open-interest-volume"
        res = session.get(url, params={"ccy": base, "period": "5m"}, timeout=5)
        if res.status_code == 200:
            data = res.json().get('data', [])
            if len(data) >= 2:
                new_oi, old_oi = float(data[0][1]), float(data[1][1])
                if old_oi > 0: return f"{((new_oi - old_oi) / old_oi) * 100:+.2f}% (5m)"
    except: pass

    time.sleep(0.2)

    # 2. إذا فشل، محاولة جلب OI على فريم 1 ساعة
    try:
        url = f"{OKX_BASE}/api/v5/rubik/stat/contracts/open-interest-volume"
        res = session.get(url, params={"ccy": base, "period": "1H"}, timeout=5)
        if res.status_code == 200:
            data = res.json().get('data', [])
            if len(data) >= 2:
                new_oi, old_oi = float(data[0][1]), float(data[1][1])
                if old_oi > 0: return f"{((new_oi - old_oi) / old_oi) * 100:+.2f}% (1H)"
    except: pass

    return "غير متوفر"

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

        # الفلترة الأساسية (بدون OI)
        if vol_1h < MIN_VOL_1H: return None
        if trd_15m < MIN_TRD_15M: return None
        if rvol < MIN_RVOL: return None

        # تحديد الاتجاه بناءً على الشمعة فقط
        signal_type = None
        if close_p > open_p: signal_type = "BUY"
        elif close_p < open_p: signal_type = "SELL"
        
        if not signal_type: return None

        # جلب الـ OI كمعلومة إضافية فقط
        oi_info = get_oi_info(symbol)
        print(f"🎯 إشارة: {symbol} ({signal_type}) | OI: {oi_info}")

        return {
            "sym": symbol, "type": signal_type, "price": close_p,
            "vol_1h": vol_1h, "oi_info": oi_info, "trd_15m": trd_15m,
            "trd_1h": trd_1h, "rvol": rvol
        }
    except: return None

def main():
    print("🎯 بدء قناص الاختراق المبكر (إلغاء شرط OI - إرسال أسرع)...")
    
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

    print(f"🔍 جاري فحص {len(top_symbols)} عملة...")
    results = []

    with ThreadPoolExecutor(max_workers=5) as ex:
        for res in as_completed([ex.submit(scan_symbol, s) for s in top_symbols]):
            if res.result(): results.append(res.result())

    results.sort(key=lambda x: abs(x['rvol']), reverse=True) # ترتيب حسب قوة الـ RVOL

    alerts_sent = 0
    for r in results:
        if r['type'] == "BUY":
            icon, title = "🚀", "بداية صعود (Pump)"
        else:
            icon, title = "🩸", "بداية هبوط (Dump)"

        msg = (
            f"{icon} <b>{title} • {r['sym']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"💵 <b>السعر:</b> <code>{r['price']}</code>\n"
            f"📊 <b>سيولة الساعة:</b> {format_money(r['vol_1h'])}\n"
            f"🔥 <b>السيولة النسبية:</b> {r['rvol']:.2f}x\n"
            f"🔢 <b>الصفقات (15m):</b> {r['trd_15m']:,} صفقة\n"
            f"🕒 <b>الصفقات (1H):</b> {r['trd_1h']:,} صفقة\n"
            f"⚡ <b>تغير العقود (OI):</b> {r['oi_info']}"
        )
        send_telegram(msg)
        alerts_sent += 1
        time.sleep(2)

    if alerts_sent == 0:
        print("ℹ️ لا توجد عملات تطابق الشروط الحالية.")
        if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
            send_telegram("✅ <b>قناص الاختراق المبكر يعمل!</b>\nتم الفحص، ولا توجد فرص حالياً.")

    print(f"✅ انتهى التشغيل. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

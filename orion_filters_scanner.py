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

# ⚙️ الشروط
MIN_VOL_1H = 500_000          # السيولة في ساعة > 500 ألف دولار
MIN_OI_CHG = 1.0              # تغير العقود المفتوحة > 1%
MIN_TRD_15M = 1000            # عدد الصفقات في 15 دقيقة > 1000
MIN_RVOL = 1.0                # السيولة النسبية > 1x
MIN_24H_VOLUME = 1_000_000    # فلتر مبدئي: سيولة يومية مليون دولار

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", 
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 EarlyBreakout/2.0"})

def safe_request(url, params=None, timeout=10):
    try:
        res = session.get(url, params=params, timeout=timeout)
        if res.status_code == 200: return res.json()
        if res.status_code == 429: time.sleep(2) # تأخير بسيط عند الحظر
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
    """جلب تغير OI من Bybit"""
    try:
        url = f"{BYBIT_BASE}/v5/market/open-interest?category=linear&symbol={symbol}&intervalTime=15min&limit=5"
        res = safe_request(url)
        if not res or not res.get('result', {}).get('list'): return None
        
        data = res['result']['list']
        new_oi = float(data[0]['openInterest'])
        old_oi = float(data[-1]['openInterest'])
        
        if old_oi == 0: return None
        return ((new_oi - old_oi) / old_oi) * 100
    except: return None

def scan_symbol(symbol):
    try:
        k15 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "15m", "limit": 20})
        if not k15: return None
        
        k1h = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "1h", "limit": 2})
        if not k1h: return None

        c15 = k15[-2]
        vol_15m = float(c15[7])
        trd_15m = int(c15[8])
        
        c1h = k1h[-2]
        vol_1h = float(c1h[7])
        trd_1h = int(c1h[8])

        avg_vol_15m = sum(float(x[7]) for x in k15[:-2]) / 19
        rvol = vol_15m / avg_vol_15m if avg_vol_15m > 0 else 0

        # الفلترة
        if vol_1h < MIN_VOL_1H: return None
        if trd_15m < MIN_TRD_15M: return None
        if rvol < MIN_RVOL: return None

        oi_chg = get_oi_change(symbol)
        if oi_chg is None or oi_chg < MIN_OI_CHG: return None

        return {
            "sym": symbol,
            "vol_1h": vol_1h,
            "oi_chg": oi_chg,
            "trd_15m": trd_15m,
            "trd_1h": trd_1h,
            "rvol": rvol
        }
    except: return None

def main():
    print("🎯 بدء قناص الاختراق المبكر (فحص السوق كاملاً)...")
    
    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers: return

    valid_tickers = []
    for t in tickers:
        if not t["symbol"].endswith("USDT"): continue
        base = t["symbol"].replace("USDT", "")
        if base in STABLE_COINS: continue
        if float(t["quoteVolume"]) < MIN_24H_VOLUME: continue
        valid_tickers.append(t)

    # 🔴 إزالة حد المئة عملة (سيقوم بفحص كل السوق)
    valid_tickers.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    top_symbols = [t["symbol"] for t in valid_tickers]

    print(f"🔍 جاري فحص {len(top_symbols)} عملة (السوق بالكامل) بحثاً عن الاختراق المبكر...")
    results = []

    # تقليل عدد العمال إلى 10 لتجنب الحظر مع هذا العدد الكبير
    with ThreadPoolExecutor(max_workers=10) as ex:
        for res in as_completed([ex.submit(scan_symbol, s) for s in top_symbols]):
            if res.result(): results.append(res.result())

    results.sort(key=lambda x: x['oi_chg'], reverse=True)

    alerts_sent = 0
    for r in results:
        msg = (
            f"🎯 <b>اصطياد بداية صعود (Early Breakout) • {r['sym']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"💵 <b>سيولة الساعة (VOL 1H):</b> {format_money(r['vol_1h'])}\n"
            f"📈 <b>تغير العقود (OI CHG):</b> +{r['oi_chg']:.2f}%\n"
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
            send_telegram("✅ <b>قناص الاختراق المبكر يعمل!</b>\nتم فحص السوق بالكامل بنجاح، ولا توجد عملات تطابق الشروط حالياً.")

    print(f"✅ انتهى التشغيل. تم فحص {len(top_symbols)} عملة. تم إرسال {alerts_sent} إشارات.")

if __name__ == "__main__":
    main()

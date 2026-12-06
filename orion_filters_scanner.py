import os
import json
import time
import requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

BINANCE_SPOT = "https://data-api.binance.vision"
BINANCE_FUTURES = "https://fapi.binance.com"
BYBIT_BASE = "https://api.bybit.com"

STABLE_COINS = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR", "USD1", "BFUSD", "RWUSD"}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionClone/1.0"})

def safe_request(url, params=None, timeout=10):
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
    if amount >= 1_000_000_000: return f"${amount/1_000_000_000:.2f}B"
    if amount >= 1_000_000: return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000: return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"

def fetch_oi_spikes(top_symbols):
    """محاكاة OI Spike: جلب تغير العقود المفتوحة ومقارنتها"""
    spikes = []
    
    def check_oi(sym):
        try:
            # جلب آخر شمعتي OI على فريم 5 دقائق
            oi_url = f"{BYBIT_BASE}/v5/market/open-interest?category=linear&symbol={sym}&intervalTime=5min&limit=2"
            oi_res = safe_request(oi_url)
            if not oi_res or not oi_res.get('result', {}).get('list'): return None
            
            data = oi_res['result']['list']
            current_oi = float(data[0]['openInterest'])
            prev_oi = float(data[1]['openInterest'])
            
            if prev_oi == 0: return None
            change = ((current_oi - prev_oi) / prev_oi) * 100
            
            if abs(change) >= 1.0: # قفزة 1% أو أكثر
                return {"sym": sym, "change": change, "oi": current_oi}
        except: pass
        return None

    with ThreadPoolExecutor(max_workers=10) as ex:
        for res in as_completed([ex.submit(check_oi, s) for s in top_symbols]):
            if res.result(): spikes.append(res.result())
            
    spikes.sort(key=lambda x: abs(x['change']), reverse=True)
    return spikes[:3]

def main():
    print("🪐 بدء ماسح Orion (Big Movers & OI Spike)...")
    
    # 1. جلب كل العملات
    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers: return

    # تصفية العملات (سيولة > 1 مليون، واستبعاد المستقرة)
    valid = []
    for t in tickers:
        if not t["symbol"].endswith("USDT"): continue
        base = t["symbol"].replace("USDT", "")
        if base in STABLE_COINS: continue
        if float(t["quoteVolume"]) < 1_000_000: continue
        valid.append(t)

    # حساب Big Movers (تغير السعر)
    top_gainers = sorted(valid, key=lambda x: float(x["priceChangePercent"]), reverse=True)[:5]
    top_losers = sorted(valid, key=lambda x: float(x["priceChangePercent"]))[:5]

    # حساب OI Spike
    top_symbols = [t["symbol"] for t in valid[:30]] # نفحص أعلى 30 عملة
    oi_spikes = fetch_oi_spikes(top_symbols)

    # بناء الرسالة (بنفس ترتيب Orion)
    now = datetime.utcnow().strftime("%H:%M UTC")
    msg = f"🪐 <b>Orion Terminal Radar</b> ({now})\n" + ("━" * 15) + "\n\n"

    msg += "🚀 <b>BIG GAINERS (Top 5)</b>\n"
    for i, t in enumerate(top_gainers, 1):
        sym = t['symbol'].replace('USDT', '')
        msg += f"{i}. <b>{sym}</b> | {float(t['priceChangePercent']):+.2f}% | Vol: {format_money(float(t['quoteVolume']))}\n"
    
    msg += "\n🩸 <b>BIG LOSERS (Top 5)</b>\n"
    for i, t in enumerate(top_losers, 1):
        sym = t['symbol'].replace('USDT', '')
        msg += f"{i}. <b>{sym}</b> | {float(t['priceChangePercent']):+.2f}% | Vol: {format_money(float(t['quoteVolume']))}\n"

    if oi_spikes:
        msg += "\n⚡ <b>OI SPIKES (5m Change)</b>\n"
        for i, o in enumerate(oi_spikes, 1):
            icon = "🟢" if o['change'] > 0 else "🔴"
            msg += f"{i}. <b>{o['sym']}</b> | {icon} {o['change']:+.2f}% | OI: {format_money(o['oi'])}\n"

    msg += "\n⚠️ <i>Data from Binance & Bybit. Not financial advice.</i>"

    send_telegram(msg)
    print("✅ تم إرسال تقرير Orion بنجاح.")

if __name__ == "__main__":
    main()

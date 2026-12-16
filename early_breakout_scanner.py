import os
import time
import json
import requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

BINANCE_SPOT = "https://data-api.binance.vision"
OKX_BASE = "https://www.okx.com"

# ⚙️ شروط التأكيد النهائي (15 دقيقة) - كما كانت
MIN_VOL_1H = 500_000
MIN_TRD_15M = 1000
MIN_RVOL = 1.0
MIN_24H_VOLUME = 1_000_000

# 🆕 شروط الإنذار المبكر (5 دقائق) - أخف لالتقاط البداية
EARLY_VOL_5M = 30_000          # سيولة 5د (30K$)
EARLY_CHANGE_5M = 1.0          # حركة 5د (1%)
EARLY_RVOL_5M = 1.5            # RVOL 5د أعلى من 1.5x

CACHE_FILE = "early_breakout_cache.json"

STABLE_COINS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDE", "USDP", "USDD", "EUR",
    "USD1", "BFUSD", "RWUSD", "PYUSD", "AEUR", "XUSD", "USDJ", "VAI", "FRAX", "RLUSD"
}

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 EarlyBreakout/10.0 (2-Level)"})


def safe_request(url, params=None, timeout=8):
    try:
        res = session.get(url, params=params, timeout=timeout)
        if res.status_code == 200:
            return res.json()
        return None
    except:
        return None


def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for cid in CHAT_IDS:
        try:
            session.post(
                url,
                json={"chat_id": cid, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=15
            )
        except:
            pass
        time.sleep(1)


def format_money(amount):
    if amount >= 1_000_000:
        return f"${amount/1_000_000:.2f}M"
    if amount >= 1_000:
        return f"${amount/1_000:.1f}K"
    return f"${amount:.0f}"


def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f:
                return json.load(f)
        except:
            return {}
    return {}


def save_cache(cache):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except:
        pass


def get_oi_info(symbol):
    base = symbol.replace("USDT", "")
    try:
        url = f"{OKX_BASE}/api/v5/rubik/stat/contracts/open-interest-volume"
        res = session.get(url, params={"ccy": base, "period": "5m"}, timeout=5)
        if res.status_code == 200:
            data = res.json().get('data', [])
            if len(data) >= 2:
                new_oi, old_oi = float(data[0][1]), float(data[1][1])
                if old_oi > 0:
                    return f"{((new_oi - old_oi) / old_oi) * 100:+.2f}% (5m)"
    except:
        pass
    time.sleep(0.2)
    try:
        url = f"{OKX_BASE}/api/v5/rubik/stat/contracts/open-interest-volume"
        res = session.get(url, params={"ccy": base, "period": "1H"}, timeout=5)
        if res.status_code == 200:
            data = res.json().get('data', [])
            if len(data) >= 2:
                new_oi, old_oi = float(data[0][1]), float(data[1][1])
                if old_oi > 0:
                    return f"{((new_oi - old_oi) / old_oi) * 100:+.2f}% (1H)"
    except:
        pass
    return "غير متوفر"


def scan_symbol(symbol, cache, now):
    """فحص مستويين: 5m (تحذير مبكر) و 15m (تأكيد نهائي)"""
    alerts = []
    try:
        k5 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "5m", "limit": 20})
        k15 = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "15m", "limit": 20})
        k1h = safe_request(f"{BINANCE_SPOT}/api/v3/klines", {"symbol": symbol, "interval": "1h", "limit": 2})

        if not (k5 and k15 and k1h):
            return alerts

        # ===== ⚠️ المستوى 1: تحذير مبكر (5 دقائق) =====
        c5 = k5[-2]
        o5 = float(c5[1])
        cl5 = float(c5[4])
        v5 = float(c5[7])
        t5 = int(c5[8])
        chg5 = ((cl5 - o5) / o5) * 100 if o5 > 0 else 0

        avg_v5 = sum(float(x[7]) for x in k5[:-2]) / 19
        rvol5 = v5 / avg_v5 if avg_v5 > 0 else 0

        if v5 >= EARLY_VOL_5M and abs(chg5) >= EARLY_CHANGE_5M and rvol5 >= EARLY_RVOL_5M:
            fp_key = f"5m_{symbol}_{c5[0]}"
            if fp_key not in cache:
                alert_type = "BUY" if chg5 > 0 else "SELL"
                alerts.append({
                    "level": "5m",
                    "sym": symbol,
                    "type": alert_type,
                    "price": cl5,
                    "vol": v5,
                    "change": chg5,
                    "rvol": rvol5,
                    "trd": t5,
                    "fp": fp_key
                })

        # ===== ✅ المستوى 2: تأكيد نهائي (15 دقيقة) =====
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

        if vol_1h >= MIN_VOL_1H and trd_15m >= MIN_TRD_15M and rvol >= MIN_RVOL:
            if close_p > open_p:
                signal_type = "BUY"
            elif close_p < open_p:
                signal_type = "SELL"
            else:
                signal_type = None

            if signal_type:
                fp_key = f"15m_{symbol}_{c15[0]}"
                if fp_key not in cache:
                    alerts.append({
                        "level": "15m",
                        "sym": symbol,
                        "type": signal_type,
                        "price": close_p,
                        "vol_1h": vol_1h,
                        "rvol": rvol,
                        "trd_15m": trd_15m,
                        "trd_1h": trd_1h,
                        "fp": fp_key
                    })

    except:
        pass
    return alerts


def main():
    print("🎯 بدء قناص الاختراق المبكر (مستويان: 5m + 15m)...")
    cache = load_cache()
    now = time.time()

    tickers = safe_request(f"{BINANCE_SPOT}/api/v3/ticker/24hr", timeout=15)
    if not tickers:
        return

    valid_tickers = []
    for t in tickers:
        if not t["symbol"].endswith("USDT"):
            continue
        base = t["symbol"].replace("USDT", "")
        if base in STABLE_COINS:
            continue
        if float(t["quoteVolume"]) < MIN_24H_VOLUME:
            continue
        valid_tickers.append(t)

    valid_tickers.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    top_symbols = [t["symbol"] for t in valid_tickers]

    print(f"🔍 جاري فحص {len(top_symbols)} عملة...")
    all_alerts = []

    with ThreadPoolExecutor(max_workers=8) as ex:
        for res in as_completed([ex.submit(scan_symbol, s, cache, now) for s in top_symbols]):
            if res.result():
                all_alerts.extend(res.result())

    level_order = {"5m": 0, "15m": 1}
    all_alerts.sort(key=lambda x: level_order.get(x["level"], 2))

    alerts_sent = 0
    for r in all_alerts:
        if r["fp"] in cache:
            continue

        if r["level"] == "5m":
            icon = "⚠️"
            title = f"تحذير مبكر ({r['type']})"
            msg = (
                f"{icon} <b>{title} • {r['sym']}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"⚡ <b>الفريم:</b> 5 دقائق (إنذار مبكر)\n"
                f"💵 <b>السعر:</b> <code>{r['price']}</code>\n"
                f"📊 <b>التغير (5د):</b> <b>{r['change']:+.2f}%</b>\n"
                f"🔥 <b>السيولة النسبية:</b> {r['rvol']:.2f}x\n"
                f"💰 <b>السيولة (5د):</b> {format_money(r['vol'])}\n"
                f"🔢 <b>الصفقات (5د):</b> {r['trd']:,}\n"
                f"💡 <i>انتظر تأكيد 15 دقيقة قبل الدخول</i>"
            )
        else:
            icon = "🚀" if r["type"] == "BUY" else "🩸"
            title = "بداية صعود (Pump)" if r["type"] == "BUY" else "بداية هبوط (Dump)"
            oi_info = get_oi_info(r["sym"])
            msg = (
                f"{icon} <b>{title} • {r['sym']}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"💵 <b>السعر:</b> <code>{r['price']}</code>\n"
                f"📊 <b>سيولة الساعة:</b> {format_money(r['vol_1h'])}\n"
                f"🔥 <b>السيولة النسبية:</b> {r['rvol']:.2f}x\n"
                f"🔢 <b>الصفقات (15m):</b> {r['trd_15m']:,} صفقة\n"
                f"🕒 <b>الصفقات (1H):</b> {r['trd_1h']:,} صفقة\n"
                f"⚡ <b>تغير العقود (OI):</b> {oi_info}"
            )

        send_telegram(msg)
        cache[r["fp"]] = now
        alerts_sent += 1
        time.sleep(2)

    save_cache(cache)

    if alerts_sent == 0:
        print("ℹ️ لا توجد عملات تطابق الشروط الحالية.")
        if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
            send_telegram("✅ <b>قناص الاختراق المبكر يعمل!</b>\nتم الفحص، ولا توجد فرص حالياً.")

    print(f"✅ انتهى التشغيل. تم إرسال {alerts_sent} إشارات.")


if __name__ == "__main__":
    main()

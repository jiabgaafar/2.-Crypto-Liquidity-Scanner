import os
import sys
import requests
from concurrent.futures import ThreadPoolExecutor

# --- إعدادات البيئة ---
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

# إعدادات البروكسي (اختياري) - لحل مشكلة الحظر الجغرافي 451
# يمكنك إضافة HTTP_PROXY في إعدادات GitHub Secrets
PROXY_URL = os.environ.get("HTTP_PROXY", "").strip()
PROXIES = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None

# عنوان API الخاص بـ Binance
BINANCE_FAPI = "https://fapi.binance.com"

def get_24h_tickers():
    try:
        r = requests.get(f"{BINANCE_FAPI}/fapi/v1/ticker/24hr", timeout=20, proxies=PROXIES)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 451:
            print("\n❌ خطأ 451: Binance تحظر عنوان IP الخاص بخادم GitHub (أمريكا).")
            print("💡 الحل: يجب استخدام بروكسي (Proxy) أو تشغيل الكود على خادم (VPS) في منطقة مسموحة.")
            print("💡 لاستخدام بروكسي: أضف متغيراً في GitHub Secrets باسم HTTP_PROXY وضع فيه رابط البروكسي.")
            sys.exit(1)
        else:
            raise e

def get_open_interest(symbol: str) -> float:
    try:
        r = requests.get(
            f"{BINANCE_FAPI}/fapi/v1/openInterest",
            params={"symbol": symbol},
            timeout=10,
            proxies=PROXIES
        )
        r.raise_for_status()
        return float(r.json().get("openInterest", 0.0))
    except Exception:
        return 0.0

def fmt_price(p: float) -> str:
    if p >= 100:
        return f"${p:,.2f}"
    return f"${p:.4f}"

def build_futures_report(limit: int = 8) -> str:
    tickers = get_24h_tickers()
    usdt_pairs = [
        t for t in tickers
        if isinstance(t, dict)
        and str(t.get("symbol", "")).endswith("USDT")
        and float(t.get("quoteVolume", 0) or 0) > 0
    ]

    # ترتيب العملات حسب حجم التداول
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
    total_pairs = len(usdt_pairs)
    top_items = usdt_pairs[:limit]

    # حساب متوسط الحجم لأعلى 50 عملة
    top_50 = usdt_pairs[:50]
    avg_vol = sum(float(x.get("quoteVolume", 0) or 0) for x in top_50) / max(len(top_50), 1)

    # جلب Open Interest بشكل متوازي (أسرع بكثير)
    with ThreadPoolExecutor(max_workers=limit) as executor:
        oi_results = list(executor.map(lambda x: get_open_interest(x["symbol"]), top_items))

    lines = [
        f"📡 <b>CryptoSignalScanfutures</b>   <code>[{len(top_items)}/{total_pairs}]</code>",
        "<code>SYMBOL  | PRICE     | CHG %</code>",
        "───────────────────────────",
    ]

    for item, oi in zip(top_items, oi_results):
        raw_sym = item["symbol"]
        sym = raw_sym.replace("USDT", "")
        price = float(item["lastPrice"])
        chg = float(item["priceChangePercent"])
        qvol = float(item["quoteVolume"])

        tags = []
        if qvol >= avg_vol * 1.2:
            tags.append("HighVol")
        if abs(chg) >= 8.0 or qvol >= avg_vol * 2.0:
            tags.append("Big")
        if oi > 0 and abs(chg) >= 4.0:
            tags.append("OI Spike")

        sign = "+" if chg >= 0 else ""
        icon = "🟢" if chg >= 0 else "🔴"
        tag_str = f"\n   └ <i>{' • '.join(tags)}</i>" if tags else ""

        lines.append(
            f"{icon} <b>{sym:<6}</b> | <code>{fmt_price(price):<9}</code> | <b>{sign}{chg:.2f}%</b>{tag_str}"
        )

    lines.append("───────────────────────────")
    lines.append("🟢 <i>Connected • Binance Futures API</i>")
    return "\n".join(lines)

def send_telegram(text: str):
    if not BOT_TOKEN or not CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in environment variables.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    
    # إرسال رسالة تيليجرام (بدون بروكسي، إلا إذا كان تيليجرام محظوراً في بلدك أيضاً)
    r = requests.post(url, json=payload, timeout=20)
    if not r.ok:
        raise RuntimeError(f"Telegram API error {r.status_code}: {r.text}")
    print("Message sent successfully!")

if __name__ == "__main__":
    report = build_futures_report(limit=8)
    send_telegram(report)

import os
import sys
import requests
from concurrent.futures import ThreadPoolExecutor

# --- إعدادات البيئة ---
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

# إعدادات البروكسي (اختياري) - إذا وضعته في إعدادات GitHub سيعمل تلقائياً
PROXY_URL = os.environ.get("HTTP_PROXY", "").strip()
PROXIES = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None

# 🌟 قائمة عناوين Binance البديلة لتجاوز الحظر الجغرافي (Geo-blocking 451)
BINANCE_ENDPOINTS = [
    "https://fapi.binance.com",
    "https://fapi1.binance.com",
    "https://fapi2.binance.com",
    "https://fapi3.binance.com",
    "https://fapi4.binance.com"
]

def make_binance_request(path: str, params: dict = None):
    """دالة ذكية تجرب عناوين Binance حتى ينجح أحدها"""
    for base_url in BINANCE_ENDPOINTS:
        try:
            url = f"{base_url}{path}"
            r = requests.get(url, params=params, proxies=PROXIES, timeout=10)
            
            # إذا كان الخطأ 451 (محظور)، جرب العنوان التالي
            if r.status_code == 451:
                continue
                
            r.raise_for_status()
            return r.json()
        except requests.exceptions.RequestException:
            continue # جرب العنوان التالي في حال فشل الاتصال
            
    raise RuntimeError("❌ فشلت جميع محاولات الاتصال بـ Binance. الخوادم محظورة (451) أو هناك مشكلة في الشبكة.")

def get_24h_tickers():
    return make_binance_request("/fapi/v1/ticker/24hr")

def get_open_interest(symbol: str) -> float:
    try:
        data = make_binance_request("/fapi/v1/openInterest", params={"symbol": symbol})
        return float(data.get("openInterest", 0.0))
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
        raise ValueError("❌ تأكد من إضافة TELEGRAM_BOT_TOKEN و TELEGRAM_CHAT_ID في إعدادات GitHub Secrets")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    
    r = requests.post(url, json=payload, proxies=PROXIES, timeout=20)
    if not r.ok:
        raise RuntimeError(f"Telegram API error {r.status_code}: {r.text}")
    print("✅ Message sent successfully!")

if __name__ == "__main__":
    try:
        print("⏳ جاري جلب البيانات من Binance...")
        report = build_futures_report(limit=8)
        send_telegram(report)
    except Exception as e:
        print(f"\n❌ حدث خطأ: {e}")
        sys.exit(1)

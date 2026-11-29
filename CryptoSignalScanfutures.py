import os
import requests

BOT_TOKEN = os.environ.get("SCANNER_TOKEN", "").strip()
CHAT_ID = os.environ.get("SCANNER_CHAT_ID", "").strip()

FUTURES_24H_URL = "https://fapi.binance.com/fapi/v1/ticker/24hr"
VISION_24H_URL = "https://data-api.binance.vision/api/v3/ticker/24hr"


def get_24h_tickers():
    headers = {"User-Agent": "Mozilla/5.0"}

    # محاولة أولى: Binance Futures
    try:
        r = requests.get(FUTURES_24H_URL, headers=headers, timeout=15)
        if r.status_code == 200:
            return r.json(), "Binance Futures"
    except Exception:
        pass

    # بديل عند حظر fapi (مثل 451 على خوادم GitHub): Binance Public Market Data
    r2 = requests.get(VISION_24H_URL, headers=headers, timeout=20)
    r2.raise_for_status()
    return r2.json(), "Binance Market Data"


def fmt_price(p: float) -> str:
    if p >= 100:
        return f"${p:,.2f}"
    return f"${p:.4f}"


def build_futures_report(limit: int = 8) -> str:
    tickers, source_name = get_24h_tickers()

    usdt_pairs = [
        t for t in tickers
        if isinstance(t, dict)
        and str(t.get("symbol", "")).endswith("USDT")
        and float(t.get("quoteVolume", 0) or 0) > 0
    ]

    # ترتيب حسب حجم التداول (High Volume)
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
    total_pairs = len(usdt_pairs)
    top_items = usdt_pairs[:limit]

    # متوسط حجم التداول لأعلى 50 عملة لتمييز HighVol و Big
    avg_vol = (
        sum(float(x.get("quoteVolume", 0) or 0) for x in usdt_pairs[:50])
        / max(len(usdt_pairs[:50]), 1)
    )

    lines = [
        f"📡 <b>CryptoSignalScanfutures</b>   <code>[{len(top_items)}/{total_pairs}]</code>",
        "<code>SYMBOL  | PRICE     | CHG %</code>",
        "───────────────────────────",
    ]

    for item in top_items:
        raw_sym = str(item["symbol"])
        sym = raw_sym[:-4]  # إزالة USDT بأمان
        price = float(item.get("lastPrice", 0) or 0)
        chg = float(item.get("priceChangePercent", 0) or 0)
        qvol = float(item.get("quoteVolume", 0) or 0)

        tags = []
        if qvol >= avg_vol * 1.2:
            tags.append("HighVol")
        if abs(chg) >= 8.0 or qvol >= avg_vol * 2.0:
            tags.append("Big")

        sign = "+" if chg >= 0 else ""
        icon = "🟢" if chg >= 0 else "🔴"
        tag_str = f"\n   └ <i>{' • '.join(tags)}</i>" if tags else ""

        lines.append(
            f"{icon} <b>{sym:<6}</b> | <code>{fmt_price(price):<9}</code> | <b>{sign}{chg:.2f}%</b>{tag_str}"
        )

    lines.append("───────────────────────────")
    lines.append(f"🟢 <i>Connected • {source_name}</i>")
    return "\n".join(lines)


def send_telegram(text: str):
    if not BOT_TOKEN or not CHAT_ID:
        raise ValueError("Missing SCANNER_TOKEN or SCANNER_CHAT_ID in environment variables.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    r = requests.post(url, json=payload, timeout=20)
    if not r.ok:
        raise RuntimeError(f"Telegram API error {r.status_code}: {r.text}")
    print("Message sent successfully!")


if __name__ == "__main__":
    report = build_futures_report(limit=8)
    send_telegram(report)
    

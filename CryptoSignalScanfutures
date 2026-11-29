import os
import requests

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BINANCE_FAPI = "https://fapi.binance.com"


def get_24h_tickers():
    r = requests.get(f"{BINANCE_FAPI}/fapi/v1/ticker/24hr", timeout=20)
    r.raise_for_status()
    return r.json()


def get_open_interest(symbol: str) -> float:
    try:
        r = requests.get(
            f"{BINANCE_FAPI}/fapi/v1/openInterest",
            params={"symbol": symbol},
            timeout=10,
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

    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
    total_pairs = len(usdt_pairs)
    top_items = usdt_pairs[:limit]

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
        raw_sym = item["symbol"]
        sym = raw_sym.replace("USDT", "")
        price = float(item["lastPrice"])
        chg = float(item["priceChangePercent"])
        qvol = float(item["quoteVolume"])
        oi = get_open_interest(raw_sym)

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
    r = requests.post(url, json=payload, timeout=20)
    if not r.ok:
        raise RuntimeError(f"Telegram API error {r.status_code}: {r.text}")
    print("Message sent successfully!")


if __name__ == "__main__":
    report = build_futures_report(limit=8)
    send_telegram(report)

import os
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

BOT_TOKEN = (
    os.getenv("WHALE_BOT_TOKEN")
    or os.getenv("BINANCE_SPOT_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or ""
).strip()

RAW_CHAT_IDS = (
    os.getenv("WHALE_CHAT_ID")
    or os.getenv("BINANCE_SPOT_CHAT_ID")
    or os.getenv("CHAT_ID")
    or ""
).strip()

CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
CACHE_FILE = "spot_market_cache.json"

SPOT_BASES = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]

MIN_QUOTE_VOLUME = 10_000_000     # حد أدنى للسيولة في السبوت (10M USDT)
TOP_N_FOR_DEEP_CHECK = 30         # عدد العملات الأعلى سيولة لفحص عدد أوامر الشراء والبيع
IMBALANCE_ALERT_PCT = 12.0        # تنبيه إذا تجاوز فرق الشراء/البيع 12% عن 50%
MIN_LIQUIDITY_JUMP = 500_000      # تنبيه إذا تغيرت السيولة مقارنة بالمسح السابق بمقدار >= 500K USDT
COOLDOWN_SECONDS = 1800           # منع تكرار إرسال تنبيه نفس العملة خلال 30 دقيقة

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 BinanceSpotWatcher/1.0"})


def spot_get(path: str, params: dict | None = None, timeout: int = 15) -> requests.Response:
    last_err = None
    for base in SPOT_BASES:
        try:
            res = session.get(f"{base}{path}", params=params, timeout=timeout)
            if res.status_code == 451:
                last_err = requests.HTTPError(f"451 from {base}", response=res)
                continue
            res.raise_for_status()
            return res
        except Exception as e:
            last_err = e
            continue
    raise last_err if last_err else RuntimeError("تعذر الوصول لنطاقات السبوت")


def load_cache() -> dict:
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def save_cache(cache: dict) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def send_telegram(text: str) -> bool:
    if not BOT_TOKEN or not CHAT_IDS:
        print("⚠️ تحذير: WHALE_BOT_TOKEN أو WHALE_CHAT_ID غير مضبوط.")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    sent_any = False

    for cid in CHAT_IDS:
        try:
            res = session.post(
                url,
                json={
                    "chat_id": cid,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            data = res.json()
            if data.get("ok"):
                sent_any = True
            else:
                print(f"❌ فشل الإرسال إلى {cid}: {data.get('description')}")
        except Exception as e:
            print(f"❌ خطأ أثناء الإرسال إلى {cid}: {e}")
        time.sleep(0.5)

    return sent_any


def fetch_spot_tickers() -> list[dict]:
    res = spot_get("/api/v3/ticker/24hr", timeout=20)
    raw = res.json()
    usdt_pairs = [
        item for item in raw
        if isinstance(item, dict)
        and str(item.get("symbol", "")).endswith("USDT")
        and float(item.get("quoteVolume", 0.0) or 0.0) >= MIN_QUOTE_VOLUME
    ]
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0.0) or 0.0), reverse=True)
    return usdt_pairs


def fetch_spot_buy_sell_counts(symbol: str, limit: int = 500) -> tuple[int, int]:
    buy_count = 0
    sell_count = 0
    try:
        res = spot_get("/api/v3/aggTrades", params={"symbol": symbol, "limit": limit}, timeout=10)
        trades = res.json()
        for t in trades:
            if t.get("m") is True:
                sell_count += 1
            else:
                buy_count += 1
    except Exception:
        pass
    return buy_count, sell_count


def analyze_spot_symbol(ticker: dict, prev_state: dict) -> dict | None:
    symbol = ticker["symbol"]
    last_price = float(ticker.get("lastPrice", 0.0) or 0.0)
    price_pct = float(ticker.get("priceChangePercent", 0.0) or 0.0)
    quote_vol = float(ticker.get("quoteVolume", 0.0) or 0.0)

    buy_orders, sell_orders = fetch_spot_buy_sell_counts(symbol, limit=500)
    total_orders = buy_orders + sell_orders
    if total_orders == 0:
        return None

    buy_pct = buy_orders / total_orders * 100.0
    sell_pct = sell_orders / total_orders * 100.0

    prev_vol = prev_state.get("quote_vol")
    vol_diff = (quote_vol - prev_vol) if (prev_vol is not None) else 0.0

    if vol_diff > 0 and buy_orders > sell_orders:
        flow_direction = "🟢 تدفق سيولة شرائية في السبوت"
    elif vol_diff > 0 and sell_orders > buy_orders:
        flow_direction = "🔴 تدفق سيولة بيعية / تصريف في السبوت"
    elif buy_orders > sell_orders:
        flow_direction = "🟢 غلبة أوامر الشراء"
    elif sell_orders > buy_orders:
        flow_direction = "🔴 غلبة أوامر البيع"
    else:
        flow_direction = "⚖️ توازن بين الشراء والبيع"

    return {
        "symbol": symbol,
        "last_price": last_price,
        "price_pct": price_pct,
        "quote_vol": quote_vol,
        "vol_diff": vol_diff,
        "buy_orders": buy_orders,
        "sell_orders": sell_orders,
        "buy_pct": buy_pct,
        "sell_pct": sell_pct,
        "flow_direction": flow_direction,
    }


def main():
    print("📡 بدء مراقبة سوق السبوت الكامل على بينانس...")
    cache = load_cache()
    now = time.time()

    try:
        tickers = fetch_spot_tickers()
    except Exception as e:
        print(f"❌ تعذر جلب بيانات السبوت من بينانس: {e}")
        return

    if not tickers:
        print("ℹ️ لا توجد عملات سبوت مطابقة للحد الأدنى للسيولة حالياً.")
        return

    candidates = tickers[:TOP_N_FOR_DEEP_CHECK]
    results = []

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {
            executor.submit(analyze_spot_symbol, t, cache.get(t["symbol"], {})): t["symbol"]
            for t in candidates
        }
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                results.append(res)

    results.sort(
        key=lambda x: (abs(x["buy_pct"] - 50.0), abs(x["vol_diff"])),
        reverse=True,
    )

    alerts_sent = 0
    for item in results:
        sym = item["symbol"]
        prev = cache.get(sym, {})
        last_alert_ts = prev.get("last_alert_ts", 0)

        cache[sym] = {
            "quote_vol": item["quote_vol"],
            "last_alert_ts": last_alert_ts,
        }

        has_strong_order_flow = abs(item["buy_pct"] - 50.0) >= IMBALANCE_ALERT_PCT
        has_liquidity_jump = abs(item["vol_diff"]) >= MIN_LIQUIDITY_JUMP

        if (has_strong_order_flow or has_liquidity_jump) and (now - last_alert_ts >= COOLDOWN_SECONDS):
            vol_diff_str = f"{item['vol_diff']:+,.0f} USDT"
            msg = (
                f"🪙 <b>رادار السبوت • {item['symbol']}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"🧭 اتجاه السيولة: <b>{item['flow_direction']}</b>\n"
                f"💧 سيولة السبوت (24س): <b>{item['quote_vol']:,.0f} USDT</b> ({vol_diff_str})\n"
                f"🟢 أوامر الشراء: <b>{item['buy_orders']}</b> ({item['buy_pct']:.1f}%)\n"
                f"🔴 أوامر البيع: <b>{item['sell_orders']}</b> ({item['sell_pct']:.1f}%)\n"
                f"💵 السعر: <b>{item['last_price']}</b> ({item['price_pct']:+.2f}%)"
            )
            if send_telegram(msg):
                cache[sym]["last_alert_ts"] = now
                alerts_sent += 1
                time.sleep(1.5)

    save_cache(cache)
    print(f"✅ انتهى فحص السبوت. تم إرسال {alerts_sent} تنبيهات.")


if __name__ == "__main__":
    main()

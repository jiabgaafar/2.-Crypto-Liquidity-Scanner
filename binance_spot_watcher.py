import os
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_ID = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_ID.split(",") if cid.strip()]
CACHE_FILE = "spot_market_cache.json"

SPOT_BASES = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]

MIN_24H_QUOTE_VOLUME = 10_000_000   # فلتر مبدئي لاختيار العملات النشطة فقط (24h)
TOP_N_FOR_DEEP_CHECK = 30           # عدد العملات الأعلى نشاطاً للفحص اللحظي
AGG_TRADES_LIMIT = 1000             # عدد الصفقات المجمعة الأخيرة لكل عملة لقياس السيولة اللحظية
LOOKBACK_SECONDS = 900              # نافذة زمنية لحظية (آخر 15 دقيقة بالمللي ثانية عند الفلترة بالزمن)
MIN_LIVE_USDT_FLOW = 150_000        # حد أدنى لصافي أو إجمالي السيولة اللحظية (USDT) لإرسال تنبيه
IMBALANCE_ALERT_PCT = 12.0          # تنبيه إذا تجاوز فرق الشراء/البيع 12% عن 50%
COOLDOWN_SECONDS = 1800             # منع تكرار إرسال تنبيه نفس العملة خلال 30 دقيقة

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 BinanceSpotWatcher/1.1"})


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
        print("⚠️ تحذير: BOT_TOKEN أو CHAT_ID غير مضبوط.")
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


def fetch_active_spot_tickers() -> list[dict]:
    res = spot_get("/api/v3/ticker/24hr", timeout=20)
    raw = res.json()
    usdt_pairs = [
        item for item in raw
        if isinstance(item, dict)
        and str(item.get("symbol", "")).endswith("USDT")
        and float(item.get("quoteVolume", 0.0) or 0.0) >= MIN_24H_QUOTE_VOLUME
    ]
    usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0.0) or 0.0), reverse=True)
    return usdt_pairs


def analyze_live_spot_flow(ticker: dict, now_sec: float) -> dict | None:
    symbol = ticker["symbol"]
    last_price = float(ticker.get("lastPrice", 0.0) or 0.0)
    price_pct = float(ticker.get("priceChangePercent", 0.0) or 0.0)

    try:
        res = spot_get(
            "/api/v3/aggTrades",
            params={"symbol": symbol, "limit": AGG_TRADES_LIMIT},
            timeout=12,
        )
        trades = res.json()
    except Exception:
        return None

    if not isinstance(trades, list) or not trades:
        return None

    cutoff_ms = int((now_sec - LOOKBACK_SECONDS) * 1000)

    # نحاول أولاً حصر الصفقات ضمن النافذة الزمنية اللحظية (آخر 15 دقيقة)
    recent_trades = [t for t in trades if int(t.get("T", 0) or 0) >= cutoff_ms]
    # إذا كانت العملة قليلة الصفقات بحيث لا تغطي 15 دقيقة ضمن 1000 صفقة، نستخدم الصفقات المتاحة في الدفعة
    target_trades = recent_trades if len(recent_trades) >= 10 else trades

    buy_orders = 0
    sell_orders = 0
    buy_usdt = 0.0
    sell_usdt = 0.0

    for t in target_trades:
        try:
            price = float(t.get("p", 0.0) or 0.0)
            qty = float(t.get("q", 0.0) or 0.0)
            usdt_val = price * qty
            is_buyer_maker = bool(t.get("m"))  # True = صفقة بيع هجومية (Taker Sell)

            if is_buyer_maker:
                sell_orders += 1
                sell_usdt += usdt_val
            else:
                buy_orders += 1
                buy_usdt += usdt_val
        except Exception:
            continue

    total_orders = buy_orders + sell_orders
    live_total_usdt = buy_usdt + sell_usdt
    if total_orders == 0 or live_total_usdt <= 0:
        return None

    net_usdt = buy_usdt - sell_usdt
    buy_pct = (buy_orders / total_orders) * 100.0
    sell_pct = (sell_orders / total_orders) * 100.0

    if net_usdt > 0 and buy_orders >= sell_orders:
        flow_direction = "🟢 دخول سيولة شرائية لحظية"
    elif net_usdt < 0 and sell_orders >= buy_orders:
        flow_direction = "🔴 خروج / تصريف سيولة بيعية لحظية"
    elif net_usdt > 0:
        flow_direction = "🟢 صافي سيولة لحظية إيجابي"
    elif net_usdt < 0:
        flow_direction = "🔴 صافي سيولة لحظية سلبي"
    else:
        flow_direction = "⚖️ تعادل لحظي"

    return {
        "symbol": symbol,
        "last_price": last_price,
        "price_pct": price_pct,
        "live_total_usdt": live_total_usdt,
        "buy_usdt": buy_usdt,
        "sell_usdt": sell_usdt,
        "net_usdt": net_usdt,
        "buy_orders": buy_orders,
        "sell_orders": sell_orders,
        "buy_pct": buy_pct,
        "sell_pct": sell_pct,
        "flow_direction": flow_direction,
    }


def main():
    print("📡 بدء مراقبة السيولة اللحظية في سوق السبوت على بينانس...")
    cache = load_cache()
    now = time.time()

    try:
        tickers = fetch_active_spot_tickers()
    except Exception as e:
        print(f"❌ تعذر جلب قائمة عملات السبوت من بينانس: {e}")
        return

    if not tickers:
        print("ℹ️ لا توجد عملات سبوت نشطة مطابقة للحد الأدنى حالياً.")
        return

    candidates = tickers[:TOP_N_FOR_DEEP_CHECK]
    results = []

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {
            executor.submit(analyze_live_spot_flow, t, now): t["symbol"]
            for t in candidates
        }
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                results.append(res)

    results.sort(
        key=lambda x: (abs(x["net_usdt"]), abs(x["buy_pct"] - 50.0)),
        reverse=True,
    )

    alerts_sent = 0
    for item in results:
        sym = item["symbol"]
        prev = cache.get(sym, {})
        last_alert_ts = prev.get("last_alert_ts", 0)

        cache[sym] = {
            "last_net_usdt": item["net_usdt"],
            "last_alert_ts": last_alert_ts,
        }

        has_live_liquidity = abs(item["net_usdt"]) >= MIN_LIVE_USDT_FLOW
        has_strong_order_flow = abs(item["buy_pct"] - 50.0) >= IMBALANCE_ALERT_PCT

        if (has_live_liquidity or has_strong_order_flow) and (now - last_alert_ts >= COOLDOWN_SECONDS):
            msg = (
                f"⚡ <b>سيولة سبوت لحظية • {item['symbol']}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"🧭 الحالة: <b>{item['flow_direction']}</b>\n"
                f"💧 السيولة اللحظية: <b>{item['live_total_usdt']:,.0f} USDT</b>\n"
                f"📈 شراء لحظي: <b>{item['buy_usdt']:,.0f} USDT</b> ({item['buy_orders']} أمر | {item['buy_pct']:.1f}%)\n"
                f"📉 بيع لحظي: <b>{item['sell_usdt']:,.0f} USDT</b> ({item['sell_orders']} أمر | {item['sell_pct']:.1f}%)\n"
                f"⚖️ صافي التدفق اللحظي: <b>{item['net_usdt']:+,.0f} USDT</b>\n"
                f"💵 السعر: <b>{item['last_price']}</b> ({item['price_pct']:+.2f}%)"
            )
            if send_telegram(msg):
                cache[sym]["last_alert_ts"] = now
                alerts_sent += 1
                time.sleep(1.5)

    save_cache(cache)
    print(f"✅ انتهى فحص السيولة اللحظية. تم إرسال {alerts_sent} تنبيهات.")


if __name__ == "__main__":
    main()
            

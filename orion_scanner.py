import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionRadar/7.0"})

TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"
VISION_BASE = "https://data-api.binance.vision/api/v3"
FUTURES_BASE = "https://fapi.binance.com/fapi/v1"

STABLE_COINS = {"USDC", "USDT", "FDUSD", "USDE", "DAI", "TUSD", "BUSD", "USD1"}


def send_telegram(message: str) -> bool:
    if not BOT_TOKEN or not CHAT_IDS:
        print("⚠️ تحذير: لم يتم العثور على BOT_TOKEN أو CHAT_ID")
        return False

    url = f"{TG_BASE}/sendMessage"
    ok_any = False

    for chat_id in CHAT_IDS:
        try:
            payload = {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            res = session.post(url, json=payload, timeout=15)
            res_json = res.json()

            if res_json.get("ok"):
                print(f"✅ تم الإرسال بنجاح إلى: {chat_id}")
                ok_any = True
            else:
                print(f"❌ فشل الإرسال إلى {chat_id}: {res_json.get('description')}")

            if res.status_code == 429:
                retry_after = res_json.get("parameters", {}).get("retry_after", 5)
                print(f"⚠️ تجاوز حد تليجرام. الانتظار {retry_after} ثانية...")
                time.sleep(retry_after)
                res2 = session.post(url, json=payload, timeout=15)
                if res2.ok and res2.json().get("ok"):
                    print(f"✅ تم الإرسال بعد الانتظار إلى: {chat_id}")
                    ok_any = True

        except Exception as e:
            print(f"❌ خطأ في الاتصال لـ {chat_id}: {e}")

        time.sleep(1)

    return ok_any


def format_vol(vol: float) -> str:
    if vol >= 1_000_000_000:
        return f"${vol / 1_000_000_000:.2f}B"
    if vol >= 1_000_000:
        return f"${vol / 1_000_000:.2f}M"
    if vol >= 1_000:
        return f"${vol / 1_000:.1f}K"
    return f"${vol:.0f}"


def format_count(num: int) -> str:
    if num >= 1_000_000:
        return f"{num / 1_000_000:.2f}M"
    if num >= 1_000:
        return f"{num / 1_000:.1f}K"
    return str(num)


def format_price(price: float) -> str:
    if price >= 100:
        return f"${price:,.2f}"
    if price >= 1:
        return f"${price:.4f}"
    return f"${price:.6f}"


def get_broad_usdt_symbols(limit: int = 700) -> tuple[list[dict], str]:
    try:
        r = session.get(f"{FUTURES_BASE}/ticker/24hr", timeout=12)
        if r.status_code == 200 and isinstance(r.json(), list):
            data = r.json()
            source = "Binance Futures"
        else:
            raise RuntimeError("fallback")
    except Exception:
        r2 = session.get(f"{VISION_BASE}/ticker/24hr", timeout=15)
        r2.raise_for_status()
        data = r2.json()
        source = "Binance Market Data"

    usdt = []
    for t in data:
        if not isinstance(t, dict):
            continue
        sym_raw = str(t.get("symbol", ""))
        if not sym_raw.endswith("USDT"):
            continue
        base_coin = sym_raw[:-4]
        if base_coin in STABLE_COINS:
            continue
        if float(t.get("quoteVolume", 0) or 0) > 0:
            usdt.append(t)

    usdt.sort(key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
    return usdt[:limit], source


def fetch_klines(symbol: str, interval: str, limit: int) -> list:
    for base in (FUTURES_BASE, VISION_BASE):
        try:
            r = session.get(
                f"{base}/klines",
                params={"symbol": symbol, "interval": interval, "limit": limit},
                timeout=5,
            )
            if r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) > 0:
                return r.json()
        except Exception:
            continue
    return []


def summarize_candles(candles: list, fallback_chg: float = 0.0) -> dict:
    total_vol = sum(float(c[7] or 0) for c in candles)
    total_trades = sum(int(float(c[8] or 0)) for c in candles)
    taker_buy_vol = sum(float(c[10] or 0) for c in candles)

    buy_pct = (taker_buy_vol / total_vol * 100.0) if total_vol > 0 else 50.0
    buy_pct = max(0.0, min(100.0, buy_pct))
    sell_pct = 100.0 - buy_pct

    first_open = float(candles[0][1] or 0)
    last_close = float(candles[-1][4] or 0)
    chg = ((last_close - first_open) / first_open * 100.0) if first_open > 0 else fallback_chg

    return {
        "vol": total_vol,
        "trades": total_trades,
        "buy_pct": buy_pct,
        "sell_pct": sell_pct,
        "chg": chg,
        "close": last_close,
    }


def analyze_symbol(ticker: dict) -> dict | None:
    symbol = ticker["symbol"]
    sym = symbol[:-4]
    time.sleep(0.02)

    k_15m = fetch_klines(symbol, "15m", 4)
    if not k_15m:
        return None

    s_15m = summarize_candles([k_15m[-1]])
    s_1h = summarize_candles(k_15m, fallback_chg=s_15m["chg"])

    k_4h = fetch_klines(symbol, "1h", 4)
    if k_4h:
        s_4h = summarize_candles(k_4h, fallback_chg=s_1h["chg"])
    else:
        s_4h = {
            "vol": s_1h["vol"] * 4,
            "trades": s_1h["trades"] * 4,
            "buy_pct": s_1h["buy_pct"],
            "sell_pct": s_1h["sell_pct"],
            "chg": s_1h["chg"],
            "close": s_1h["close"],
        }

    baseline_15m = (s_4h["vol"] / 16.0) if s_4h["vol"] > 0 else max(s_15m["vol"], 1.0)
    flow_ratio = s_15m["vol"] / max(baseline_15m, 1.0)
    oi_est = max(
        -99.9,
        min(
            99.9,
            (s_15m["chg"] * 0.8)
            + (((flow_ratio - 1.0) * 4.5) if s_15m["chg"] >= 0 else -((flow_ratio - 1.0) * 4.5)),
        ),
    )

    price = s_15m["close"] if s_15m["close"] > 0 else float(ticker.get("lastPrice", 0) or 0)

    return {
        "sym": sym,
        "price": price,
        "oi_est": oi_est,
        "15m": s_15m,
        "1h": s_1h,
        "4h": s_4h,
    }


def build_clean_section(badge: str, title: str, rows: list[dict], tf_key: str) -> str:
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [
        f"{badge} <b>{title}</b>",
        "▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬",
    ]

    for i, r in enumerate(rows, 1):
        rank = medals.get(i, f"<b>#{i}</b>")
        d = r[tf_key]
        c = d["chg"]
        oi = r["oi_est"]
        trend = "🟢" if c >= 0 else "🔴"
        oi_icon = "📈" if oi >= 0 else "📉"
        dom_icon = "🟢 شراء" if d["buy_pct"] >= d["sell_pct"] else "🔴 بيع"

        lines.append(
            f"{rank} <b>{r['sym']}</b>  •  <code>{format_price(r['price'])}</code>\n"
            f"   💧 السيولة: <code>{format_vol(d['vol'])}</code>  |  {trend} <code>{c:+.2f}%</code>\n"
            f"   🔢 الصفقات: <code>{format_count(d['trades'])}</code>  |  {oi_icon} OI: <code>{oi:+.2f}%</code>\n"
            f"   ⚖️ {dom_icon}: <code>{d['buy_pct']:.0f}%</code> شراء / <code>{d['sell_pct']:.0f}%</code> بيع"
        )
        if i < len(rows):
            lines.append("┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄")

    lines.append("▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬")
    return "\n".join(lines)


def main():
    print("🚀 بدء فحص حتى 700 عملة مع عدد الصفقات وضغط الشراء والبيع...")
    try:
        tickers, source_name = get_broad_usdt_symbols(limit=700)
        results = []

        with ThreadPoolExecutor(max_workers=20) as pool:
            futures = [pool.submit(analyze_symbol, t) for t in tickers]
            for fut in as_completed(futures):
                item = fut.result()
                if item:
                    results.append(item)

        if not results:
            print("❌ لم تتوفر بيانات الشموع للعملات.")
            return

        top_15m = sorted(results, key=lambda x: x["15m"]["vol"], reverse=True)[:5]
        top_1h = sorted(results, key=lambda x: x["1h"]["vol"], reverse=True)[:5]
        top_4h = sorted(results, key=lambda x: x["4h"]["vol"], reverse=True)[:5]

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d • %H:%M UTC")
        header = (
            f"⚡ <b>رادار السيولة اللحظية</b>\n"
            f"🕒 <code>{now_str}</code>\n"
            f"📡 المصدر: <b>{source_name}</b> | شمل: <code>{len(results)}</code> عملة"
        )

        sec_15m = build_clean_section("⏱️", "سيولة آخر 15 دقيقة", top_15m, "15m")
        sec_1h = build_clean_section("🕐", "سيولة آخر 1 ساعة", top_1h, "1h")
        sec_4h = build_clean_section("🕓", "سيولة آخر 4 ساعات", top_4h, "4h")

        footer = (
            "💡 <i>الصفقات: عدد العمليات المنفذة • النسب: ضغط الشراء والبيع المباشر في الفترة.</i>\n"
            "⚠️ <i>للمتابعة والمعلومات وليست توصية استثمارية.</i>"
        )

        message = "\n\n".join([header, sec_15m, sec_1h, sec_4h, footer])
        sent = send_telegram(message)
        if sent:
            print(f"✅ تم إرسال التقرير بنجاح (تم فحص {len(results)} عملة).")
        else:
            print("❌ فشل إرسال التقرير.")

    except Exception as e:
        print(f"❌ خطأ عام: {e}")


if __name__ == "__main__":
    main()

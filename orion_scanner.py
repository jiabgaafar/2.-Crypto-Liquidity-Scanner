import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionRadar/6.0"})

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


def format_price(price: float) -> str:
    if price >= 100:
        return f"${price:,.2f}"
    if price >= 1:
        return f"${price:.4f}"
    return f"${price:.6f}"


def get_broad_usdt_symbols(limit: int = 700) -> tuple[list[dict], str]:
    """يجلب حتى 700 زوج USDT (باستثناء العملات المستقرة)."""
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


def analyze_symbol(ticker: dict) -> dict | None:
    symbol = ticker["symbol"]
    sym = symbol[:-4]
    time.sleep(0.02)

    # جلب آخر 4 شموع 15m (تعطي آخر 15 دقيقة وآخر ساعة)
    k_15m = fetch_klines(symbol, "15m", 4)
    if not k_15m:
        return None

    last_15m = k_15m[-1]
    vol_15m = float(last_15m[7] or 0)
    open_15m = float(last_15m[1] or 0)
    close_15m = float(last_15m[4] or 0)
    chg_15m = ((close_15m - open_15m) / open_15m * 100.0) if open_15m > 0 else 0.0

    vol_1h = sum(float(c[7] or 0) for c in k_15m)
    if float(k_15m[0][1] or 0) > 0:
        chg_1h = ((close_15m - float(k_15m[0][1])) / float(k_15m[0][1]) * 100.0)
    else:
        chg_1h = chg_15m

    # جلب آخر 4 شموع 1h (تعطي آخر 4 ساعات)
    k_4h = fetch_klines(symbol, "1h", 4)
    vol_4h = sum(float(c[7] or 0) for c in k_4h) if k_4h else vol_1h * 4
    if k_4h and float(k_4h[0][1] or 0) > 0:
        chg_4h = ((close_15m - float(k_4h[0][1])) / float(k_4h[0][1]) * 100.0)
    else:
        chg_4h = chg_1h

    baseline_15m = (vol_4h / 16.0) if vol_4h > 0 else max(vol_15m, 1.0)
    flow_ratio = vol_15m / max(baseline_15m, 1.0)
    oi_est = max(
        -99.9,
        min(
            99.9,
            (chg_15m * 0.8)
            + (((flow_ratio - 1.0) * 4.5) if chg_15m >= 0 else -((flow_ratio - 1.0) * 4.5)),
        ),
    )

    return {
        "sym": sym,
        "price": close_15m if close_15m > 0 else float(ticker.get("lastPrice", 0) or 0),
        "vol_15m": vol_15m,
        "chg_15m": chg_15m,
        "vol_1h": vol_1h,
        "chg_1h": chg_1h,
        "vol_4h": vol_4h,
        "chg_4h": chg_4h,
        "oi_est": oi_est,
    }


def build_clean_section(badge: str, title: str, rows: list[dict], vol_key: str, chg_key: str) -> str:
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [
        f"{badge} <b>{title}</b>",
        "▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬",
    ]

    for i, r in enumerate(rows, 1):
        rank = medals.get(i, f"<b>#{i}</b>")
        v = r[vol_key]
        c = r[chg_key]
        oi = r["oi_est"]
        trend = "🟢" if c >= 0 else "🔴"
        oi_icon = "📈" if oi >= 0 else "📉"

        lines.append(
            f"{rank} <b>{r['sym']}</b>  •  <code>{format_price(r['price'])}</code>\n"
            f"   💧 السيولة: <code>{format_vol(v)}</code>  |  {trend} <code>{c:+.2f}%</code>\n"
            f"   {oi_icon} نسبة OI: <code>{oi:+.2f}%</code>"
        )
        if i < len(rows):
            lines.append("┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄")

    lines.append("▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬")
    return "\n".join(lines)


def main():
    print("🚀 بدء فحص حتى 700 عملة...")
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

        top_15m = sorted(results, key=lambda x: x["vol_15m"], reverse=True)[:5]
        top_1h = sorted(results, key=lambda x: x["vol_1h"], reverse=True)[:5]
        top_4h = sorted(results, key=lambda x: x["vol_4h"], reverse=True)[:5]

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d • %H:%M UTC")
        header = (
            f"⚡ <b>رادار السيولة اللحظية</b>\n"
            f"🕒 <code>{now_str}</code>\n"
            f"📡 المصدر: <b>{source_name}</b> | شمل: <code>{len(results)}</code> عملة"
        )

        sec_15m = build_clean_section("⏱️", "سيولة آخر 15 دقيقة", top_15m, "vol_15m", "chg_15m")
        sec_1h = build_clean_section("🕐", "سيولة آخر 1 ساعة", top_1h, "vol_1h", "chg_1h")
        sec_4h = build_clean_section("🕓", "سيولة آخر 4 ساعات", top_4h, "vol_4h", "chg_4h")

        footer = (
            "💡 <i>فحص واسع لأزواج USDT في الفواصل الزمنية المحددة.</i>\n"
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
                

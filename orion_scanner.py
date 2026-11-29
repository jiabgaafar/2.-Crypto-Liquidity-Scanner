import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionRadar/3.0"})

TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"
VISION_BASE = "https://data-api.binance.vision/api/v3"
FUTURES_BASE = "https://fapi.binance.com/fapi/v1"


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


def get_top_usdt_symbols(limit: int = 45) -> tuple[list[dict], str]:
    """نختار أنشط أزواج USDT لقياس سيولتها اللحظية في 15m و 1h و 4h بسرعة"""
    try:
        r = session.get(f"{FUTURES_BASE}/ticker/24hr", timeout=10)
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

    usdt = [
        t for t in data
        if isinstance(t, dict)
        and str(t.get("symbol", "")).endswith("USDT")
        and float(t.get("quoteVolume", 0) or 0) > 2_000_000
    ]
    usdt.sort(key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
    return usdt[:limit], source


def fetch_klines(symbol: str, interval: str, limit: int) -> list:
    for base in (FUTURES_BASE, VISION_BASE):
        try:
            r = session.get(
                f"{base}/klines",
                params={"symbol": symbol, "interval": interval, "limit": limit},
                timeout=8,
            )
            if r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) > 0:
                return r.json()
        except Exception:
            continue
    return []


def analyze_symbol(ticker: dict) -> dict | None:
    symbol = ticker["symbol"]
    sym = symbol[:-4]

    # 1) سيولة آخر 15 دقيقة (شمعة 15m واحدة)
    k_15m = fetch_klines(symbol, "15m", 2)
    if not k_15m:
        return None
    last_15m = k_15m[-1]
    vol_15m = float(last_15m[7] or 0)  # quote asset volume
    open_15m = float(last_15m[1] or 0)
    close_15m = float(last_15m[4] or 0)
    chg_15m = ((close_15m - open_15m) / open_15m * 100.0) if open_15m > 0 else 0.0

    # 2) سيولة آخر ساعة (آخر 4 شموع 15m)
    k_1h = fetch_klines(symbol, "15m", 4)
    vol_1h = sum(float(c[7] or 0) for c in k_1h) if k_1h else vol_15m * 4
    if k_1h and float(k_1h[0][1] or 0) > 0:
        open_1h = float(k_1h[0][1])
        close_1h = float(k_1h[-1][4])
        chg_1h = ((close_1h - open_1h) / open_1h * 100.0)
    else:
        chg_1h = chg_15m

    # 3) سيولة آخر 4 ساعات (آخر 4 شموع 1h)
    k_4h = fetch_klines(symbol, "1h", 4)
    vol_4h = sum(float(c[7] or 0) for c in k_4h) if k_4h else vol_1h * 4
    if k_4h and float(k_4h[0][1] or 0) > 0:
        open_4h = float(k_4h[0][1])
        close_4h = float(k_4h[-1][4])
        chg_4h = ((close_4h - open_4h) / open_4h * 100.0)
    else:
        chg_4h = chg_1h

    # قراءة OI تقريبية للزخم اللحظي (تغير السعر مع تضخم السيولة القصيرة)
    baseline_15m = (vol_4h / 16.0) if vol_4h > 0 else max(vol_15m, 1.0)
    flow_ratio = vol_15m / max(baseline_15m, 1.0)
    oi_est = max(-99.9, min(99.9, (chg_15m * 0.8) + ((flow_ratio - 1.0) * 4.5 if chg_15m >= 0 else -(flow_ratio - 1.0) * 4.5)))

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


def build_frame_box(title: str, rows: list[dict], vol_key: str, chg_key: str) -> str:
    lines = [
        f"┏━━━━━━━━━━━━━━┓",
        f"┃ <b>{title}</b>",
        f"┗━━━━━━━━━━━━━━┛",
    ]
    for i, r in enumerate(rows, 1):
        v = r[vol_key]
        c = r[chg_key]
        oi = r["oi_est"]
        dot = "🟢" if c >= 0 else "🔴"
        lines.append(
            f"{i}. <b>{r['sym']}</b> | <code>{format_price(r['price'])}</code>\n"
            f"   💧 سيولة: <b>{format_vol(v)}</b> | {dot} <b>{c:+.2f}%</b>\n"
            f"   📊 OI تقديري: <b>{oi:+.2f}%</b>"
        )
        if i < len(rows):
            lines.append("──────────────")
    return "\n".join(lines)


def main():
    print("🚀 بدء فحص السيولة اللحظية (15m / 1h / 4h)...")
    try:
        tickers, source_name = get_top_usdt_symbols(limit=45)
        results = []

        with ThreadPoolExecutor(max_workers=8) as pool:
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

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d | %H:%M UTC")
        header = (
            f"⚡ <b>رادار السيولة اللحظية (بدون 24 ساعة)</b>\n"
            f"🕒 الوقت: <code>{now_str}</code>\n"
            f"📡 المصدر: <b>{source_name}</b>"
        )

        box_15m = build_frame_box("⏱️ سيولة آخر 15 دقيقة", top_15m, "vol_15m", "chg_15m")
        box_1h = build_frame_box("🕐 سيولة آخر 1 ساعة", top_1h, "vol_1h", "chg_1h")
        box_4h = build_frame_box("🕓 سيولة آخر 4 ساعات", top_4h, "vol_4h", "chg_4h")

        note = (
            "📌 <b>ملاحظة:</b> الأرقام محسوبة من شموع التداول للفترة المحددة فقط "
            "(15 دقيقة، ساعة، 4 ساعات) وليس لإجمالي 24 ساعة.\n"
            "⚠️ <i>للمتابعة فقط وليست توصية استثمارية.</i>"
        )

        message = "\n\n".join([header, box_15m, box_1h, box_4h, note])
        sent = send_telegram(message)
        if sent:
            print("✅ تم إرسال تقرير السيولة اللحظية بنجاح.")
        else:
            print("❌ فشل إرسال التقرير.")

    except Exception as e:
        print(f"❌ خطأ عام: {e}")


if __name__ == "__main__":
    main()
    

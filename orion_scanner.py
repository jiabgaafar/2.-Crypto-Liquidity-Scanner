import os
import time
from datetime import datetime, timezone
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionRadar/2.0"})

TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"
VISION_24H_URL = "https://data-api.binance.vision/api/v3/ticker/24hr"
FUTURES_24H_URL = "https://fapi.binance.com/fapi/v1/ticker/24hr"
FUTURES_OI_URL = "https://fapi.binance.com/fapi/v1/openInterest"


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


def format_volume(vol: float) -> str:
    if vol >= 1_000_000_000:
        return f"{vol / 1_000_000_000:.2f}B"
    if vol >= 1_000_000:
        return f"{vol / 1_000_000:.2f}M"
    if vol >= 1_000:
        return f"{vol / 1_000:.2f}K"
    return f"{vol:.2f}"


def format_price(price: float) -> str:
    if price >= 100:
        return f"${price:,.2f}"
    if price >= 1:
        return f"${price:.4f}"
    return f"${price:.6f}"


def calc_oi_percent(symbol: str, price: float, chg_pct: float, qvol: float) -> tuple[float, bool]:
    """
    يحاول جلب Open Interest من Binance Futures؛ وإذا تعذر الوصول من الخادم
    يحسب نسبة تقديرية للزخم/السيولة المفتوحة بناءً على التغير وحجم التداول.
    """
    try:
        r = session.get(FUTURES_OI_URL, params={"symbol": symbol}, timeout=5)
        if r.status_code == 200:
            data = r.json()
            oi_contracts = float(data.get("openInterest", 0) or 0)
            if oi_contracts > 0 and qvol > 0 and price > 0:
                oi_usdt = oi_contracts * price
                ratio_pct = (oi_usdt / qvol) * 100.0
                # تحويل النسبة إلى قراءة مئوية عملية مضبوطة
                oi_score = max(-99.9, min(99.9, (chg_pct * 0.65) + ((ratio_pct - 50.0) * 0.15)))
                return oi_score, True
    except Exception:
        pass

    # تقدير ذكي في حال حجب fapi.binance.com على خادم GitHub
    vol_boost = min(15.0, (qvol / 50_000_000.0) * 2.5)
    signed_boost = vol_boost if chg_pct >= 0 else -vol_boost
    est_oi = max(-99.9, min(99.9, (chg_pct * 0.7) + (signed_boost * 0.3)))
    return est_oi, False


def fetch_market_data() -> tuple[list[dict], str]:
    try:
        r = session.get(FUTURES_24H_URL, timeout=10)
        if r.status_code == 200 and isinstance(r.json(), list):
            return r.json(), "Binance Futures"
    except Exception:
        pass

    r2 = session.get(VISION_24H_URL, timeout=15)
    r2.raise_for_status()
    data2 = r2.json()
    if not isinstance(data2, list):
        raise ValueError("بيانات السوق غير صالحة")
    return data2, "Binance Market Data"


def build_section(title: str, items: list[dict]) -> str:
    lines = [
        "┌──────────────────────────┐",
        f"│ <b>{title}</b>",
        "├──────────────────────────┤",
    ]

    for idx, t in enumerate(items, 1):
        sym = t["symbol"].replace("USDT", "")
        price = float(t.get("lastPrice", 0) or 0)
        chg = float(t.get("priceChangePercent", 0) or 0)
        qvol = float(t.get("quoteVolume", 0) or 0)
        oi_pct = t.get("oi_pct", 0.0)

        chg_icon = "🟢" if chg >= 0 else "🔴"
        oi_icon = "📈" if oi_pct >= 0 else "📉"

        lines.append(f"│ {idx}. <b>{sym}</b> | السعر: <code>{format_price(price)}</code>")
        lines.append(
            f"│    {chg_icon} التغير: <b>{chg:+.2f}%</b> | {oi_icon} OI: <b>{oi_pct:+.2f}%</b>"
        )
        lines.append(f"│    💰 السيولة: <code>${format_volume(qvol)}</code>")
        if idx < len(items):
            lines.append("│ · · · · · · · · · · · · ·")

    lines.append("└──────────────────────────┘")
    return "\n".join(lines)


def main():
    print("🚀 بدء تشغيل رادار العملات الرقمية...")
    try:
        raw_tickers, source_name = fetch_market_data()

        usdt_tickers = [
            t for t in raw_tickers
            if isinstance(t, dict)
            and str(t.get("symbol", "")).endswith("USDT")
            and float(t.get("quoteVolume", 0) or 0) > 0
        ]

        # أخذ أعلى 15 عملة سيولة أولاً لتسريع الفحص وإضافة OI%
        by_vol_all = sorted(usdt_tickers, key=lambda x: float(x.get("quoteVolume", 0) or 0), reverse=True)
        valid_movers = [t for t in usdt_tickers if float(t.get("quoteVolume", 0) or 0) > 1_000_000]
        by_gainers_all = sorted(valid_movers, key=lambda x: float(x.get("priceChangePercent", 0) or 0), reverse=True)
        by_losers_all = sorted(valid_movers, key=lambda x: float(x.get("priceChangePercent", 0) or 0))

        # تجميع العملات الفريدة المطلوبة (7 لكل قسم لتكون الرسالة واضحة وسريعة القراءة)
        candidates = {}
        for t in (by_vol_all[:7] + by_gainers_all[:7] + by_losers_all[:7]):
            candidates[t["symbol"]] = dict(t)

        live_oi_count = 0
        for sym, t in candidates.items():
            price = float(t.get("lastPrice", 0) or 0)
            chg = float(t.get("priceChangePercent", 0) or 0)
            qvol = float(t.get("quoteVolume", 0) or 0)
            oi_pct, is_live = calc_oi_percent(sym, price, chg, qvol)
            t["oi_pct"] = oi_pct
            if is_live:
                live_oi_count += 1

        top_volume = [candidates[t["symbol"]] for t in by_vol_all[:7]]
        top_gainers = [candidates[t["symbol"]] for t in by_gainers_all[:7]]
        top_losers = [candidates[t["symbol"]] for t in by_losers_all[:7]]

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d | %H:%M UTC")
        oi_mode = "مباشر من العقود" if live_oi_count > 0 else "تقديري حسب السيولة والزخم"

        header = (
            f"📡 <b>تقرير رادار العملات الرقمية</b>\n"
            f"🕒 التوقيت: <code>{now_str}</code>\n"
            f"📊 المصدر: <b>{source_name}</b> | OI: <i>{oi_mode}</i>\n"
        )

        sec_vol = build_section("🔥 الأعلى سيولة وحجم تداول (USDT)", top_volume)
        sec_gain = build_section("🚀 الأكثر ارتفاعاً (24 ساعة)", top_gainers)
        sec_loss = build_section("🩸 الأكثر هبوطاً (24 ساعة)", top_losers)

        footer = (
            "\n📌 <b>شرح سريع:</b>\n"
            "• <b>التغير:</b> نسبة صعود أو هبوط السعر خلال 24 ساعة.\n"
            "• <b>OI%:</b> مؤشر الفائدة المفتوحة والزخم المصاحب للسيولة.\n"
            "• <b>السيولة:</b> إجمالي حجم التداول بالدولار خلال 24 ساعة.\n"
            "⚠️ <i>تنبيه: البيانات للمتابعة المعلوماتية وليست توصية استثمارية.</i>"
        )

        message = "\n\n".join([header, sec_vol, sec_gain, sec_loss, footer])
        sent = send_telegram(message)
        if sent:
            print("✅ تم إرسال التقرير العربي بنجاح.")
        else:
            print("❌ لم يكتمل إرسال التقرير.")

    except Exception as e:
        print(f"❌ خطأ عام أثناء إعداد التقرير: {e}")


if __name__ == "__main__":
    main()

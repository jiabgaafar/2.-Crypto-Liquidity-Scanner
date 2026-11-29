import os
import requests
from datetime import datetime
import time

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
RAW_CHAT_IDS = os.getenv("CHAT_ID", "").strip()
CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]
EVENT_NAME = os.getenv("GITHUB_EVENT_NAME", "")

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 OrionRadar/1.0"})
TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"
BINANCE_BASE = "https://data-api.binance.vision/api/v3"

def send_telegram(message):
    if not BOT_TOKEN or not CHAT_IDS: return False
    url = f"{TG_BASE}/sendMessage"
    for chat_id in CHAT_IDS:
        try:
            res = session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
            if res.status_code == 429:
                time.sleep(5)
                session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
        except Exception: pass
        time.sleep(1) # تأخير بسيط بين الرسائل

def format_volume(vol):
    if vol >= 1_000_000_000: return f"{vol/1_000_000_000:.2f}B"
    if vol >= 1_000_000: return f"{vol/1_000_000:.2f}M"
    if vol >= 1_000: return f"{vol/1_000:.2f}K"
    return f"{vol:.2f}"

def main():
    print("🚀 بدء بوت Orion Radar...")
    try:
        # جلب جميع بيانات التداول لمرة واحدة
        res = session.get(f"{BINANCE_BASE}/ticker/24hr", timeout=15).json()
        if not isinstance(res, list):
            print("❌ فشل في جلب البيانات من Binance")
            return

        # تصفية العملات مقابل USDT فقط
        usdt_tickers = [t for t in res if t['symbol'].endswith('USDT')]

        # 1. أعلى العملات من حيث الحجم (High Volume)
        top_volume = sorted(usdt_tickers, key=lambda x: float(x['quoteVolume']), reverse=True)[:10]

        # 2. أكبر الرابحين (Top Gainers)
        # نستبعد العملات ذات السيولة الضعيفة جداً (أقل من 1 مليون دولار) لتجنب التلاعب
        valid_tickers = [t for t in usdt_tickers if float(t['quoteVolume']) > 1_000_000]
        top_gainers = sorted(valid_tickers, key=lambda x: float(x['priceChangePercent']), reverse=True)[:10]

        # 3. أكبر الخاسرين (Top Losers)
        top_losers = sorted(valid_tickers, key=lambda x: float(x['priceChangePercent']))[:10]

        now_str = datetime.utcnow().strftime("%H:%M UTC")
        message = f"🪐 <b>Orion Terminal Radar</b> ({now_str})\n" + ("—" * 25) + "\n\n"

        message += "🔥 <b>HIGH VOLUME (USDT)</b>\n"
        for i, t in enumerate(top_volume, 1):
            sym = t['symbol'].replace('USDT', '')
            message += f"{i}. <b>{sym}</b> | Vol: ${format_volume(float(t['quoteVolume']))} | {float(t['priceChangePercent']):+.2f}%\n"
        message += "\n"

        message += "🚀 <b>TOP GAINERS</b>\n"
        for i, t in enumerate(top_gainers, 1):
            sym = t['symbol'].replace('USDT', '')
            message += f"{i}. <b>{sym}</b> | {float(t['priceChangePercent']):+.2f}% | P: {float(t['lastPrice']):.4f}\n"
        message += "\n"

        message += "🩸 <b>TOP LOSERS</b>\n"
        for i, t in enumerate(top_losers, 1):
            sym = t['symbol'].replace('USDT', '')
            message += f"{i}. <b>{sym}</b> | {float(t['priceChangePercent']):+.2f}% | P: {float(t['lastPrice']):.4f}\n"

        message += "\n⚠️ <i>Not financial advice. Data from Binance.</i>"
        
        send_telegram(message)
        print("✅ تم إرسال تقرير Orion بنجاح.")

    except Exception as e:
        print(f"❌ خطأ: {e}")

if __name__ == "__main__":
    main()

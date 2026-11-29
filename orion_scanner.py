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
    if not BOT_TOKEN or not CHAT_IDS: 
        print("⚠️ تحذير: لم يتم العثور على BOT_TOKEN أو CHAT_ID")
        return False
        
    url = f"{TG_BASE}/sendMessage"
    for chat_id in CHAT_IDS:
        try:
            res = session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
            res_json = res.json()
            
            if res_json.get("ok"):
                print(f"✅ تم الإرسال بنجاح إلى: {chat_id}")
            else:
                print(f"❌ فشل الإرسال إلى {chat_id}: {res_json.get('description')}")
            
            # معالجة الحظر المؤقت من تيليجرام
            if res.status_code == 429:
                retry_after = res_json.get("parameters", {}).get("retry_after", 5)
                print(f"⚠️ تجاوز حد تيليجرام. الانتظار {retry_after} ثانية...")
                time.sleep(retry_after)
                session.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=15)
                
        except Exception as e: 
            print(f"❌ خطأ في الاتصال لـ {chat_id}: {e}")
        
        time.sleep(1) # تأخير بسيط بين الرسائل

def format_volume(vol):
    if vol >= 1_000_000_000: return f"{vol/1_000_000_000:.2f}B"
    if vol >= 1_000_000: return f"{vol/1_000_000:.2f}M"
    if vol >= 1_000: return f"{vol/1_000:.2f}K"
    return f"{vol:.2f}"

def main():
    print("🚀 بدء بوت Orion Radar...")
    try:
        res = session.get(f"{BINANCE_BASE}/ticker/24hr", timeout=15).json()
        if not isinstance(res, list):
            print("❌ فشل في جلب البيانات من Binance")
            return

        usdt_tickers = [t for t in res if t['symbol'].endswith('USDT')]
        top_volume = sorted(usdt_tickers, key=lambda x: float(x['quoteVolume']), reverse=True)[:10]
        
        valid_tickers = [t for t in usdt_tickers if float(t['quoteVolume']) > 1_000_000]
        top_gainers = sorted(valid_tickers, key=lambda x: float(x['priceChangePercent']), reverse=True)[:10]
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
        print(f"❌ خطأ عام: {e}")

if __name__ == "__main__":
    main()

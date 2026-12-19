import json
from pathlib import Path
import os
import re
import time
import smtplib
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://thecanarapost.com/todays-rubber-price-ujire/"
STATE_FILE = "last_price.txt"
CHECK_INTERVAL_SECONDS = 20
CHECKS_PER_RUN = 13  # 13 x 20s = ~4m 20s per 5-minute GitHub Action run

def get_today_ist_str():
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist).strftime("%d.%m.%Y")

def fetch_latest_block():
    url = f"{BASE_URL}?t={int(time.time())}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    article = soup.find("div", class_="entry-content")
    if not article:
        return None

    full_text = article.get_text("\n", strip=True)
    match = re.search(r"(Date:\s*\d{2}\.\d{2}\.\d{4}.*?)(?=\nDate:|\Z)", full_text, re.DOTALL)
    if not match:
        return None

    latest_block = match.group(1).strip()

    # Ignore if the top block's date does not match today's date in IST
    today_str = get_today_ist_str()
    if today_str not in latest_block.splitlines()[0]:
        return None

    return latest_block

def send_telegram(body_text):
    token = os.environ.get("TG_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT_ID")
    if not token or not chat_id:
        return

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": f"🌴 *Ujire Rubber Price Updated*\n\n{body_text}\n\n{BASE_URL}",
        "parse_mode": "Markdown",
    }
    response = requests.post(api_url, json=payload, timeout=15)
    response.raise_for_status()
    if not response.json().get("ok"):
        raise ValueError("Telegram rejected message")

def send_email(body_text):
    email_user = os.environ.get("EMAIL_USER")
    email_pass = os.environ.get("EMAIL_PASS")
    if not email_user or not email_pass:
        return

    date_line = body_text.splitlines()[0]
    msg = EmailMessage()
    msg.set_content(f"Ujire Rubber Price Updated ({date_line}):\n\n{body_text}\n\nLink: {BASE_URL}")
    msg["Subject"] = f"Ujire Rubber Price - {date_line}"
    msg["From"] = email_user
    msg["To"] = email_user

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(email_user, email_pass)
        smtp.send_message(msg)


STATE = Path("rubber_delivery.json")


def send_lifeos(block, baseline):
    url = os.environ["LIFEOS_RUBBER_WEBHOOK_URL"].strip()
    secret = os.environ["LIFEOS_RUBBER_WEBHOOK_SECRET"].strip()
    if not secret or not re.fullmatch(
        r"https://[a-z0-9]+\.supabase\.co/functions/v1/ingest-rubber-prices", url
    ):
        raise ValueError("Invalid LifeOS configuration")
    body = {"raw_block": block}
    if baseline:
        body["event_type"] = "baseline_import"
    response = requests.post(
        url, json=body, headers={"x-rubber-webhook-secret": secret},
        timeout=25, allow_redirects=False,
    )
    if not 200 <= response.status_code < 300:
        raise ValueError(f"HTTP {response.status_code}")
    result = response.json()
    if result.get("error") or result.get("success") is False:
        raise ValueError("LifeOS rejected the update")
    print("LifeOS accepted", block.splitlines()[0], "HTTP", response.status_code, flush=True)


def save(queue):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(queue, indent=2) + "\n", encoding="utf8")
    temp.replace(STATE)


def deliver(queue):
    blocked = set()
    for item in list(queue):
        for channel in item["pending"][:]:
            if channel in blocked:
                continue
            try:
                if channel == "lifeos":
                    send_lifeos(item["block"], item["baseline"])
                elif channel == "telegram":
                    send_telegram(item["block"])
                elif channel == "email":
                    send_email(item["block"])
                else:
                    raise ValueError("Unknown channel")
            except Exception as exc:
                blocked.add(channel)
                print(f"::warning::{channel} pending retry ({type(exc).__name__})")
                continue
            item["pending"].remove(channel)
            save(queue)
        if not item["pending"]:
            queue.remove(item)
    save(queue)


def monitor_loop():
    path = Path(STATE_FILE)
    last = path.read_text(encoding="utf8").strip() if path.exists() else ""
    if STATE.exists():
        queue = json.loads(STATE.read_text(encoding="utf8"))
    else:
        queue = [{"block": last, "baseline": True, "pending": ["lifeos"]}] if last else []
    deliver(queue)
    for i in range(CHECKS_PER_RUN):
        try:
            block = fetch_latest_block()
        except Exception as exc:
            print(f"Check {i+1} failed ({type(exc).__name__})")
            block = None
        if block and block != last:
            channels = ["lifeos"]
            if os.getenv("TG_BOT_TOKEN") and os.getenv("TG_CHAT_ID"):
                channels.append("telegram")
            if os.getenv("EMAIL_USER") and os.getenv("EMAIL_PASS"):
                channels.append("email")
            queue.append({"block": block, "baseline": False, "pending": channels})
            save(queue)
            path.write_text(block, encoding="utf8")
            deliver(queue)
            return
        if i + 1 < CHECKS_PER_RUN:
            time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    monitor_loop()

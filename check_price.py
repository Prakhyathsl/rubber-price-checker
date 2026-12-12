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
    requests.post(api_url, json=payload, timeout=15)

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

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(email_user, email_pass)
        smtp.send_message(msg)

def monitor_loop():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_content = f.read().strip()
    except FileNotFoundError:
        last_content = ""

    for i in range(CHECKS_PER_RUN):
        try:
            latest_block = fetch_latest_block()
            if latest_block and latest_block != last_content:
                with open(STATE_FILE, "w", encoding="utf-8") as f:
                    f.write(latest_block)
                last_content = latest_block
                send_telegram(latest_block)
                send_email(latest_block)
                break  # Exit immediately so GitHub Actions commits last_price.txt right away
        except Exception as e:
            print(f"Check {i+1} error: {e}")

        if i < CHECKS_PER_RUN - 1:
            time.sleep(CHECK_INTERVAL_SECONDS)

if __name__ == "__main__":
    monitor_loop()
    

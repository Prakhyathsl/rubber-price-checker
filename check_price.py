import os
import re
import time
import smtplib
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://thecanarapost.com/todays-rubber-price-ujire/"
STATE_FILE = "last_price.txt"

def check_price():
    # Bypass CDN/WordPress page cache using a timestamp parameter
    url = f"{BASE_URL}?t={int(time.time())}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    response = requests.get(url, headers=headers, timeout=20)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    article = soup.find("div", class_="entry-content")
    if not article:
        return

    full_text = article.get_text("\n", strip=True)

    # Grab only the top (latest) Date block up to the next Date: entry
    match = re.search(r"(Date:\s*\d{2}\.\d{2}\.\d{4}.*?)(?=\nDate:|\Z)", full_text, re.DOTALL)
    if not match:
        return

    latest_block = match.group(1).strip()

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_content = f.read().strip()
    except FileNotFoundError:
        last_content = ""

    # Triggers whenever a new date is added OR an existing price is modified
    if latest_block != last_content:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            f.write(latest_block)
        send_email(latest_block)

def send_email(body_text):
    email_user = os.environ["EMAIL_USER"]
    email_pass = os.environ["EMAIL_PASS"]
    date_line = body_text.splitlines()[0]

    msg = EmailMessage()
    msg.set_content(f"Ujire Rubber Price Updated ({date_line}):\n\n{body_text}\n\nLink: {BASE_URL}")
    msg["Subject"] = f"Ujire Rubber Price - {date_line}"
    msg["From"] = email_user
    msg["To"] = email_user

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(email_user, email_pass)
        smtp.send_message(msg)

if __name__ == "__main__":
    check_price()

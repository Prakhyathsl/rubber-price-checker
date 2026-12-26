import json
from pathlib import Path
import os
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://thecanarapost.com/todays-rubber-price-ujire/"
STATE_FILE = "last_price.txt"
CHECK_INTERVAL_SECONDS = 20
CHECKS_PER_RUN = 13

def get_today_ist_str():
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist).strftime("%d.%m.%Y")

def read_article(text, today):
    # Only a dated, explicit full-line closure counts. Do not infer it from
    # stale rates, a government holiday or an ambiguous article headline.
    blocks = re.finditer(
        r"(?im)^Date:\s*(\d{2}\.\d{2}\.\d{4})(.*?)(?=^Date:|\Z)",
        text, re.S
    )
    closed = set()
    readable = False
    latest = None
    for match in blocks:
        try:
            day = datetime.strptime(match[1], "%d.%m.%Y").date()
        except ValueError:
            continue
        if not today - timedelta(days=60) <= day <= today + timedelta(days=1):
            continue
        lines = [line.strip(" .!") for line in match[2].splitlines() if line.strip()]
        if lines and re.fullmatch(
            r"(?i)(?:(?:ujire )?(?:rubber )?market (?:is )?closed(?: today)?|market holiday|"
            r"(?:ರಬ್ಬರ್ )?ಮಾರುಕಟ್ಟೆ (?:ರಜೆ|ಮುಚ್ಚಲಾಗಿದೆ))", lines[0]
        ):
            if day >= today:
                closed.add(day.isoformat())
            readable = True
        elif sum(bool(re.search(r"\d+\.\d+|[-:–—]\s*₹?\s*\d+", line)) for line in lines) >= 6:
            readable = True
            if day == today and latest is None:
                latest = match[0].strip()
    if not readable:
        raise requests.RequestException("Unrecognized publication")
    return latest, sorted(closed)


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
        raise requests.RequestException("Missing article")

    full_text = article.get_text("\n", strip=True)
    today = datetime.strptime(get_today_ist_str(), "%d.%m.%Y").date()
    return read_article(full_text, today)


STATE = Path("rubber_delivery.json")


def post_event(body):
    url = os.environ["LIFEOS_RUBBER_WEBHOOK_URL"].strip()
    secret = os.environ["LIFEOS_RUBBER_WEBHOOK_SECRET"].strip()
    if not secret or not re.fullmatch(
        r"https://[a-z0-9]+\.supabase\.co/functions/v1/ingest-rubber-prices", url
    ):
        raise ValueError("Invalid LifeOS configuration")
    response = requests.post(
        url, json=body, headers={"x-rubber-webhook-secret": secret},
        timeout=25, allow_redirects=False,
    )
    if not 200 <= response.status_code < 300:
        raise ValueError(f"HTTP {response.status_code}")
    result = response.json()
    if result.get("ok") is False or result.get("error") or result.get("success") is False:
        raise ValueError("LifeOS rejected the update")
    if body.get("event_type") in ("market_check", "market_preview"):
        if result.get("market_check_version") != 1:
            raise ValueError("Receiver does not support market checks")
        print("Market status:", result.get("status"), "Eligible events:", result.get("events"))
    print("LifeOS accepted", body.get("event_type", "price_update"), response.status_code, flush=True)


def save(queue):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(queue, indent=2) + "\n", encoding="utf8")
    temp.replace(STATE)


def deliver(queue):
    # Only carry forward pending LifeOS work from older mixed-channel queues.
    queue[:] = [item for item in queue if "lifeos" in item["pending"]]
    for item in queue:
        item["pending"] = ["lifeos"]
    save(queue)
    while queue:
        item = queue[0]
        body = {"raw_block": item["block"]}
        if item["baseline"]:
            body["event_type"] = "baseline_import"
        post_event(body)
        queue.pop(0)
        save(queue)


def monitor_loop():
    if os.getenv("LIFEOS_PREVIEW") == "true":
        _, dates = fetch_latest_block()
        post_event({"event_type": "market_preview", "source_available": True, "closed_dates": dates})
        return
    path = Path(STATE_FILE)
    last = path.read_text(encoding="utf8").strip() if path.exists() else ""
    if STATE.exists():
        queue = json.loads(STATE.read_text(encoding="utf8"))
    else:
        queue = [{"block": last, "baseline": True, "pending": ["lifeos"]}] if last else []
    deliver(queue)
    # A scheduled check must run even when no price was published.
    # Only enable after the receiver supports this event explicitly.
    tick = os.getenv("LIFEOS_MARKET_CHECKS") == "true"
    closed_dates = []
    available = False
    for i in range(CHECKS_PER_RUN):
        try:
            block, closed_dates = fetch_latest_block()
            available = True
        except requests.RequestException as exc:
            print(f"Check {i+1} failed ({type(exc).__name__})")
            available = False
            block = None
        if block and block != last:
            queue.append({"block": block, "baseline": False, "pending": ["lifeos"]})
            save(queue)
            path.write_text(block, encoding="utf8")
            deliver(queue)
            break
        if i + 1 < CHECKS_PER_RUN:
            time.sleep(CHECK_INTERVAL_SECONDS)
    if tick:
        post_event({"event_type": "market_check", "source_available": available, "closed_dates": closed_dates if available else []})
    if not available:
        raise RuntimeError("No readable market source this run")
    if not queue:
        print("LifeOS queue empty")


if __name__ == "__main__":
    try:
        monitor_loop()
    except Exception as exc:
        raise SystemExit(f"Monitor failed ({type(exc).__name__})") from None

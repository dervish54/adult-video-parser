"""Session management for nsfw.realfakegirls.com.

Cookies are persisted in data/rfg_cookies.json. When they expire the parser
calls ensure_cookies(), which re-runs the magic-link login through the
temporary mailbox configured in .env:

    RFG_EMAIL           mailbox used for the account
    RFG_MAIL_PROVIDER   "guerrillamail" or "mailtm"
    RFG_MAIL_SID        guerrillamail sid_token  (provider=guerrillamail)
    RFG_MAIL_PASSWORD   mail.tm account password (provider=mailtm)
"""
import json
import logging
import re
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

BASE = "https://nsfw.realfakegirls.com"
COOKIE_PATH = Path("data/rfg_cookies.json")
MAGIC_RE = re.compile(r'https://realfakegirls\.com/auth/magic/verify[^"<)\s]+')


def load_cookies() -> dict:
    if not COOKIE_PATH.exists():
        return {}
    try:
        return json.loads(COOKIE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_cookies(cookies: dict) -> None:
    COOKIE_PATH.parent.mkdir(parents=True, exist_ok=True)
    COOKIE_PATH.write_text(json.dumps(cookies), encoding="utf-8")


def cookies_valid(cookies: dict) -> bool:
    if not cookies:
        return False
    try:
        r = httpx.get(f"{BASE}/api/feed", params={"feed": "tag", "tag": "nsfw", "offset": "0"},
                      cookies=cookies, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        return r.status_code == 200 and r.text.startswith("{")
    except httpx.HTTPError:
        return False


def _poll_guerrillamail(sid: str, timeout: int) -> str:
    client = httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get("https://api.guerrillamail.com/ajax.php",
                       params={"f": "check_email", "seq": "0", "sid_token": sid})
        for m in r.json().get("list", []):
            if "realfakegirls" not in (m["mail_from"] + m["mail_subject"]).lower():
                continue
            body = client.get("https://api.guerrillamail.com/ajax.php",
                              params={"f": "fetch_email", "email_id": m["mail_id"],
                                      "sid_token": sid}).json().get("mail_body", "")
            match = MAGIC_RE.search(body)
            if match:
                return match.group(0)
        time.sleep(5)
    raise TimeoutError("guerrillamail: magic link never arrived")


def _poll_mailtm(address: str, password: str, timeout: int) -> str:
    client = httpx.Client(timeout=20)
    token = client.post("https://api.mail.tm/token",
                        json={"address": address, "password": password}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    deadline = time.time() + timeout
    while time.time() < deadline:
        for m in client.get("https://api.mail.tm/messages", headers=headers).json().get("hydra:member", []):
            msg = client.get("https://api.mail.tm/messages/" + m["id"], headers=headers).json()
            body = (msg.get("html") or [""])[0] or msg.get("text", "")
            match = MAGIC_RE.search(body)
            if match:
                return match.group(0).replace("&amp;", "&")
        time.sleep(5)
    raise TimeoutError("mail.tm: magic link never arrived")


def poll_magic_link(provider: str, email: str, sid: str = "", password: str = "",
                    timeout: int = 240) -> str:
    if provider == "guerrillamail":
        return _poll_guerrillamail(sid, timeout)
    return _poll_mailtm(email, password, timeout)


def login(email: str, provider: str, sid: str = "", password: str = "") -> dict:
    """Full magic-link login via Playwright + temp mailbox. Returns cookie dict."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(f"{BASE}/enter", wait_until="domcontentloaded", timeout=60000)
        page.fill("input[type=email]", email)
        page.click('button:has-text("Continue with email")')
        page.wait_for_timeout(5000)
        magic = poll_magic_link(provider, email, sid, password)
        try:
            page.goto(magic, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            page.wait_for_timeout(8000)
        page.wait_for_timeout(5000)
        # pass the 18+ gate so media URLs unlock
        page.goto(f"{BASE}/nsfw", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        confirm = page.get_by_text(re.compile("Confirm 18"))
        if confirm.count():
            confirm.first.click()
            page.wait_for_timeout(3000)
        cookies = {c["name"]: c["value"] for c in ctx.cookies()}
        browser.close()
    save_cookies(cookies)
    log.info("rfg: fresh login, %d cookies saved", len(cookies))
    return cookies


def ensure_cookies(email: str = "", provider: str = "guerrillamail",
                   sid: str = "", password: str = "") -> dict:
    cookies = load_cookies()
    if cookies_valid(cookies):
        return cookies
    if not email:
        return cookies
    log.info("rfg: cookies stale, re-logging via %s", email)
    try:
        return login(email, provider, sid, password)
    except Exception:
        log.exception("rfg: re-login failed")
        return cookies

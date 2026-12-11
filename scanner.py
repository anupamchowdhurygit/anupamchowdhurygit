import email
import hashlib
import imaplib
import re
import sqlite3
from datetime import datetime
from urllib.parse import urlparse, urlunparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
import requests
import yaml

from gemini_client import CONFIG, score_job_with_gemini


def init_db():
    conn = sqlite3.connect("jobs.db")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            job_hash TEXT PRIMARY KEY,
            company TEXT,
            title TEXT,
            location TEXT,
            url TEXT,
            description TEXT,
            match_score INTEGER,
            fit_reason TEXT,
            status TEXT DEFAULT 'NEW',
            discovered_at TEXT
        )
    """)
    conn.commit()
    return conn


def job_exists(conn, job_hash: str) -> bool:
    cur = conn.execute("SELECT 1 FROM jobs WHERE job_hash = ?", (job_hash,))
    return cur.fetchone() is not None


def matches_basic_filters(title: str, location: str) -> bool:
    t_lower = title.lower()
    l_lower = location.lower()
    loc_ok = any(loc.lower() in l_lower for loc in CONFIG["search_criteria"]["locations"])
    title_ok = any(t.lower() in t_lower for t in CONFIG["search_criteria"]["target_titles"])
    return loc_ok and title_ok


def save_job(conn, job_hash, company, title, location, url, description, score, reason):
    conn.execute(
        "INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'NEW', ?)",
        (
            job_hash,
            company,
            title,
            location,
            url,
            description,
            score,
            reason,
            datetime.now().strftime("%Y-%m-%d %H:%M"),
        ),
    )
    conn.commit()
    print(f"[+] Saved ({score}%): {company} - {title}")


def fetch_greenhouse(conn):
    for board in CONFIG.get("ats_boards", {}).get("greenhouse", []):
        url = f"https://boards-api.greenhouse.io/v1/boards/{board['slug']}/jobs?content=true"
        try:
            jobs = requests.get(url, timeout=15).json().get("jobs", [])
            for j in jobs:
                title = j.get("title", "")
                loc = j.get("location", {}).get("name", "")
                link = j.get("absolute_url", "")
                if not matches_basic_filters(title, loc):
                    continue
                h = hashlib.sha256(link.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                desc_text = BeautifulSoup(j.get("content", ""), "html.parser").get_text(" ", strip=True)
                score, reason = score_job_with_gemini(board["name"], title, desc_text)
                if score >= CONFIG["search_criteria"]["min_match_score"]:
                    save_job(conn, h, board["name"], title, loc, link, desc_text, score, reason)
        except Exception as e:
            print(f"Greenhouse error ({board['name']}): {e}")


def fetch_lever(conn):
    for board in CONFIG.get("ats_boards", {}).get("lever", []):
        url = f"https://api.lever.co/v0/postings/{board['slug']}?mode=json"
        try:
            jobs = requests.get(url, timeout=15).json()
            for j in jobs:
                title = j.get("text", "")
                loc = j.get("categories", {}).get("location", "")
                link = j.get("hostedUrl", "")
                if not matches_basic_filters(title, loc):
                    continue
                h = hashlib.sha256(link.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                desc_text = j.get("descriptionPlain", "")
                score, reason = score_job_with_gemini(board["name"], title, desc_text)
                if score >= CONFIG["search_criteria"]["min_match_score"]:
                    save_job(conn, h, board["name"], title, loc, link, desc_text, score, reason)
        except Exception as e:
            print(f"Lever error ({board['name']}): {e}")


def fetch_workday(conn):
    for wd in CONFIG.get("ats_boards", {}).get("workday", []):
        api_url = f"{wd['base_url']}/wday/cxs/{wd['tenant']}/{wd['site']}/jobs"
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0",
        }
        payload = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "Dubai"}
        try:
            resp = requests.post(api_url, json=payload, headers=headers, timeout=20)
            postings = resp.json().get("jobPostings", [])
            for job in postings:
                title = job.get("title", "")
                loc = job.get("locationsText", "Dubai, UAE")
                ext_path = job.get("externalPath", "")
                full_url = f"{wd['base_url']}/en-US/{wd['site']}{ext_path}"
                if not matches_basic_filters(title, loc):
                    continue
                h = hashlib.sha256(full_url.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                jd_api = f"{wd['base_url']}/wday/cxs/{wd['tenant']}/{wd['site']}{ext_path}"
                jd_data = requests.get(jd_api, headers=headers, timeout=15).json()
                desc_html = jd_data.get("jobPostingInfo", {}).get("jobDescription", "")
                desc_text = BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True)
                score, reason = score_job_with_gemini(wd["name"], title, desc_text)
                if score >= CONFIG["search_criteria"]["min_match_score"]:
                    save_job(conn, h, wd["name"], title, loc, full_url, desc_text, score, reason)
        except Exception as e:
            print(f"Workday error ({wd['name']}): {e}")


def clean_tracking_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    if "linkedin.com" in parsed.netloc:
        clean_path = parsed.path.split("?")[0]
        return urlunparse((parsed.scheme, parsed.netloc, clean_path, "", "", ""))
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", parsed.query, ""))


def fetch_gmail_alerts(conn):
    cfg = CONFIG.get("email_alerts", {})
    if not cfg.get("enabled"):
        return

    job_url_patterns = re.compile(
        r"https?://(?:www\.)?(?:linkedin\.com/comm/jobs/view/\d+|linkedin\.com/jobs/view/\d+|"
        r"jobs\.careers\.microsoft\.com/global/en/job/\d+|bayt\.com/en/uae/jobs/[^\s"'>]+|"
        r"gulftalent\.com/uae/jobs/[^\s"'>]+)"
    )

    try:
        mail = imaplib.IMAP4_SSL(cfg["imap_server"])
        mail.login(cfg["email_address"], cfg["app_password"])
        mail.select(f'"{cfg["gmail_label"]}"')

        _, message_numbers = mail.search(None, "UNSEEN")
        for num in message_numbers[0].split():
            _, msg_data = mail.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            subject = msg.get("Subject", "Job Alert")

            html_body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/html":
                        html_body += part.get_payload(decode=True).decode("utf-8", errors="ignore")
            else:
                html_body = msg.get_payload(decode=True).decode("utf-8", errors="ignore")

            soup = BeautifulSoup(html_body, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if not job_url_patterns.search(href):
                    continue
                clean_url = clean_tracking_url(href)
                title = a.get_text(" ", strip=True) or subject
                if len(title) < 6:
                    continue
                if not any(t.lower() in title.lower() for t in CONFIG["search_criteria"]["target_titles"]):
                    continue
                h = hashlib.sha256(clean_url.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                source = (
                    "Microsoft"
                    if "microsoft.com" in clean_url
                    else ("LinkedIn" if "linkedin.com" in clean_url else "UAE Job Alert")
                )
                desc_text = f"Email alert ({subject}): {title} - {clean_url}"
                score, reason = score_job_with_gemini(source, title, desc_text)
                if score >= CONFIG["search_criteria"]["min_match_score"]:
                    save_job(conn, h, source, title, "Dubai, UAE", clean_url, desc_text, score, reason)

            mail.store(num, "+FLAGS", "\\Seen")
        mail.logout()
    except Exception as e:
        print(f"Gmail IMAP parser error: {e}")


def fetch_custom_portals(conn):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        for portal in CONFIG.get("custom_portals", []):
            try:
                page.goto(portal["url"], wait_until="networkidle", timeout=30000)
                links = page.locator("a").all()
                for a in links:
                    href = a.get_attribute("href") or ""
                    text = a.inner_text().strip()
                    if len(text) < 8 or not any(
                        t.lower() in text.lower() for t in CONFIG["search_criteria"]["target_titles"]
                    ):
                        continue
                    full_url = href if href.startswith("http") else f"{portal['url'].rstrip('/')}/{href.lstrip('/')}"
                    h = hashlib.sha256(full_url.encode()).hexdigest()
                    if job_exists(conn, h):
                        continue
                    score, reason = score_job_with_gemini(portal["name"], text, text)
                    if score >= CONFIG["search_criteria"]["min_match_score"]:
                        save_job(conn, h, portal["name"], text, "Dubai, UAE", full_url, text, score, reason)
            except Exception as e:
                print(f"Portal error ({portal['name']}): {e}")
        browser.close()


if __name__ == "__main__":
    print("Starting Dubai Job Radar scan (powered by Gemini Free API)...")
    db = init_db()
    fetch_greenhouse(db)
    fetch_lever(db)
    fetch_workday(db)
    fetch_gmail_alerts(db)
    fetch_custom_portals(db)
    print("Scan complete.")

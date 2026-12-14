import email
import hashlib
import imaplib
import os
import re
import sqlite3
from datetime import datetime
from urllib.parse import urljoin, urlparse, urlunparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
import requests
import yaml

from gemini_client import CONFIG, score_job_with_gemini

JOB_URL_PATTERNS = re.compile(
    r"https?://(?:www\.)?(?:"
    r"linkedin\.com/(?:comm/)?jobs/view/\d+|"
    r"jobs\.careers\.microsoft\.com/global/en/job/\d+|"
    r"bayt\.com/en/uae/jobs/[^\s\"'<>]+|"
    r"gulftalent\.com/uae/jobs/[^\s\"'<>]+|"
    r"naukrigulf\.com/[^\s\"'<>]+)"
)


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
    title_ok = any(
        re.search(rf"\b{re.escape(target.lower())}\b", t_lower)
        for target in CONFIG["search_criteria"]["target_titles"]
    )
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


def score_and_save_job(conn, job_hash, company, title, location, url, description):
    score, reason = score_job_with_gemini(company, title, description)
    threshold = CONFIG["search_criteria"]["min_match_score"]
    if score >= threshold:
        save_job(conn, job_hash, company, title, location, url, description, score, reason)
    elif not reason.startswith("Gemini scoring error:"):
        print(f"[-] Below threshold ({score}% < {threshold}%): {company} - {title}: {reason}")


def response_json(response, source):
    content_type = response.headers.get("content-type", "unknown")
    if not response.ok:
        details = []
        retry_after = response.headers.get("retry-after")
        if retry_after:
            details.append(f"retry-after={retry_after}")
        if "json" in content_type.lower():
            body_excerpt = " ".join(response.text.split())[:240]
            if body_excerpt:
                details.append(body_excerpt)
        suffix = f": {'; '.join(details)}" if details else ""
        raise requests.HTTPError(
            f"{source} returned HTTP {response.status_code} ({content_type}){suffix}",
            response=response,
        )
    try:
        return response.json()
    except ValueError as e:
        raise ValueError(
            f"{source} returned a non-JSON response (HTTP {response.status_code}, {content_type})"
        ) from e


def fetch_greenhouse(conn):
    for board in CONFIG.get("ats_boards", {}).get("greenhouse", []):
        url = f"https://boards-api.greenhouse.io/v1/boards/{board['slug']}/jobs?content=true"
        try:
            payload = response_json(requests.get(url, timeout=15), f"Greenhouse ({board['name']})")
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs", []), list):
                raise ValueError("Expected a JSON object containing a jobs list")
            jobs = payload.get("jobs", [])
            matched = 0
            for j in jobs:
                title = j.get("title", "")
                loc = j.get("location", {}).get("name", "")
                link = j.get("absolute_url", "")
                if not matches_basic_filters(title, loc):
                    continue
                matched += 1
                h = hashlib.sha256(link.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                desc_text = BeautifulSoup(j.get("content", ""), "html.parser").get_text(" ", strip=True)
                score_and_save_job(conn, h, board["name"], title, loc, link, desc_text)
            print(f"Greenhouse ({board['name']}): {len(jobs)} fetched, {matched} matched filters")
        except Exception as e:
            print(f"Greenhouse error ({board['name']}): {e}")


def fetch_lever(conn):
    for board in CONFIG.get("ats_boards", {}).get("lever", []):
        url = f"https://api.lever.co/v0/postings/{board['slug']}?mode=json"
        try:
            jobs = response_json(requests.get(url, timeout=15), f"Lever ({board['name']})")
            if not isinstance(jobs, list):
                raise ValueError(f"Expected a JSON list of jobs, received {type(jobs).__name__}")
            matched = 0
            for j in jobs:
                title = j.get("text", "")
                loc = j.get("categories", {}).get("location", "")
                link = j.get("hostedUrl", "")
                if not matches_basic_filters(title, loc):
                    continue
                matched += 1
                h = hashlib.sha256(link.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                desc_text = j.get("descriptionPlain", "")
                score_and_save_job(conn, h, board["name"], title, loc, link, desc_text)
            print(f"Lever ({board['name']}): {len(jobs)} fetched, {matched} matched filters")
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
            data = response_json(resp, f"Workday ({wd['name']})")
            if not isinstance(data, dict) or not isinstance(data.get("jobPostings", []), list):
                raise ValueError("Expected a JSON object containing a jobPostings list")
            postings = data.get("jobPostings", [])
            matched = 0
            for job in postings:
                title = job.get("title", "")
                loc = job.get("locationsText", "Dubai, UAE")
                ext_path = job.get("externalPath", "")
                full_url = f"{wd['base_url']}/en-US/{wd['site']}{ext_path}"
                if not matches_basic_filters(title, loc):
                    continue
                matched += 1
                h = hashlib.sha256(full_url.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                jd_api = f"{wd['base_url']}/wday/cxs/{wd['tenant']}/{wd['site']}{ext_path}"
                jd_data = response_json(
                    requests.get(jd_api, headers=headers, timeout=15),
                    f"Workday job details ({wd['name']})",
                )
                if not isinstance(jd_data, dict):
                    raise ValueError("Expected a JSON object for job details")
                desc_html = jd_data.get("jobPostingInfo", {}).get("jobDescription", "")
                desc_text = BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True)
                score_and_save_job(conn, h, wd["name"], title, loc, full_url, desc_text)
            print(f"Workday ({wd['name']}): {len(postings)} fetched, {matched} matched filters")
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
        print("Gmail job-alert ingestion is disabled in config.yaml")
        return

    app_password = os.environ.get("GMAIL_APP_PASSWORD", "")
    if not app_password:
        print("Gmail job-alert error: GMAIL_APP_PASSWORD is not set in the local .env file")
        return

    try:
        mail = imaplib.IMAP4_SSL(cfg["imap_server"])
        mail.login(cfg["email_address"], app_password)
        mail.select(f'"{cfg["gmail_label"]}"')

        _, message_numbers = mail.search(None, "UNSEEN")
        processed_messages = 0
        matching_links = 0
        for num in message_numbers[0].split():
            _, msg_data = mail.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            subject = msg.get("Subject", "Job Alert")

            body_parts = []
            parts = msg.walk() if msg.is_multipart() else [msg]
            for part in parts:
                if part.get_content_type() not in ("text/html", "text/plain"):
                    continue
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    body_parts.append(payload.decode(charset, errors="replace"))

            soup = BeautifulSoup("\n".join(body_parts), "html.parser")
            links = {}
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if not JOB_URL_PATTERNS.search(href):
                    continue
                title = a.get_text(" ", strip=True) or subject
                context = a.parent.get_text(" ", strip=True) if a.parent else title
                links.setdefault(href, (title, context))

            body_text = soup.get_text(" ", strip=True)
            for match in JOB_URL_PATTERNS.finditer(body_text):
                href = match.group(0).rstrip(".,;:)>]")
                links.setdefault(href, (subject, body_text[:4000]))

            matching_links += len(links)
            for href, (title, context) in links.items():
                clean_url = clean_tracking_url(href)
                if len(title) < 6:
                    continue
                if not matches_basic_filters(title, "Dubai, UAE"):
                    continue
                h = hashlib.sha256(clean_url.encode()).hexdigest()
                if job_exists(conn, h):
                    continue
                host = (urlparse(clean_url).hostname or "").lower()
                if host.endswith("microsoft.com"):
                    source = "Microsoft"
                elif host.endswith("linkedin.com"):
                    source = "LinkedIn"
                elif host.endswith("naukrigulf.com"):
                    source = "Naukrigulf"
                elif host.endswith("bayt.com"):
                    source = "Bayt"
                elif host.endswith("gulftalent.com"):
                    source = "GulfTalent"
                else:
                    source = "UAE Job Alert"
                desc_text = f"Email alert ({subject}): {context[:4000]} - {clean_url}"
                score_and_save_job(conn, h, source, title, "Dubai, UAE", clean_url, desc_text)

            mail.store(num, "+FLAGS", "\\Seen")
            processed_messages += 1
        mail.logout()
        print(
            f"Gmail job alerts: {processed_messages} messages processed, "
            f"{matching_links} supported job links found"
        )
    except Exception as e:
        print(f"Gmail IMAP parser error: {e}")


def fetch_custom_portals(conn):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        for portal in CONFIG.get("custom_portals", []):
            try:
                page.goto(portal["url"], wait_until="domcontentloaded", timeout=30000)
                links = page.locator("a:visible").all()
                matched = 0
                for a in links:
                    href = a.get_attribute("href") or ""
                    if not href:
                        continue
                    lines = [line.strip() for line in a.inner_text().splitlines() if line.strip()]
                    if not lines:
                        continue
                    title = lines[-2] if len(lines) > 1 else lines[0]
                    location = lines[-1] if len(lines) > 1 else "Dubai, UAE"
                    if len(title) < 6 or not matches_basic_filters(title, location):
                        continue
                    text = " ".join(lines)
                    full_url = urljoin(portal["url"], href)
                    h = hashlib.sha256(full_url.encode()).hexdigest()
                    if job_exists(conn, h):
                        continue
                    matched += 1
                    description = text
                    try:
                        response = requests.get(
                            full_url,
                            headers={"User-Agent": "Mozilla/5.0"},
                            timeout=20,
                        )
                        response.raise_for_status()
                        detail_page = BeautifulSoup(response.text, "html.parser")
                        main = detail_page.select_one("main") or detail_page.select_one("article")
                        if main:
                            detail_text = main.get_text(" ", strip=True)
                            if len(detail_text) >= 200:
                                description = detail_text
                            else:
                                print(
                                    f"Portal detail warning ({portal['name']} - {title}): "
                                    "description is too short; using listing text"
                                )
                        else:
                            print(
                                f"Portal detail warning ({portal['name']} - {title}): "
                                "no main/article content; using listing text"
                            )
                    except requests.RequestException as e:
                        print(f"Portal detail warning ({portal['name']} - {title}): {e}; using listing text")
                    score_and_save_job(
                        conn,
                        h,
                        portal["name"],
                        title,
                        location,
                        full_url,
                        description,
                    )
                print(f"Portal ({portal['name']}): {len(links)} visible links, {matched} matched filters")
            except Exception as e:
                print(f"Portal error ({portal['name']}): {e}")
        browser.close()


if __name__ == "__main__":
    print("Starting Dubai Job Radar scan (powered by Gemini Free API)...")
    db = init_db()
    before_count = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    fetch_greenhouse(db)
    fetch_lever(db)
    fetch_workday(db)
    fetch_gmail_alerts(db)
    fetch_custom_portals(db)
    after_count = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    print(f"Jobs saved this run: {after_count - before_count}; total in database: {after_count}")
    print("Scan complete.")

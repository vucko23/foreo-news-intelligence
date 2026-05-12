# scrapers/metro.py

from __future__ import annotations

import re
import time
from datetime import datetime
from urllib.parse import quote

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://metro.co.uk"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# =========================
# Helper Functions
# =========================

def _clean_text(text: str | None) -> str | None:
    if not text:
        return None

    text = re.sub(r"\s+", " ", text)
    text = text.replace("\xa0", " ").strip()

    return text or None


def _extract_date_from_url(url: str) -> str | None:
    """
    Metro URLs contain the article date:
    /2026/03/30/article-name-12345/
    """

    match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)

    if not match:
        return None

    try:
        year, month, day = match.groups()
        dt = datetime.strptime(f"{year}-{month}-{day}", "%Y-%m-%d")
        return dt.isoformat()
    except Exception:
        return None


def _parse_datetime(date_str: str | None) -> datetime | None:
    if not date_str:
        return None

    formats = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except Exception:
            continue

    return None


def _is_date_in_range(
    date_str: str | None,
    start_date: datetime,
    end_date: datetime,
) -> bool:
    dt = _parse_datetime(date_str)

    if not dt:
        return False

    if dt.tzinfo:
        dt = dt.replace(tzinfo=None)

    return start_date <= dt <= end_date


# =========================
# Link Collection Logic
# =========================

def _collect_article_links(
    page,
    query: str,
    start_date: datetime,
    end_date: datetime,
    max_pages: int = 20,
) -> list[str]:

    collected_urls = set()

    encoded_query = quote(query)

    for page_num in range(1, max_pages + 1):

        search_url = (
            f"https://metro.co.uk/search/?q={encoded_query}"
            f"#gsc.tab=0&gsc.q={encoded_query}"
            f"&gsc.sort=date&gsc.page={page_num}"
        )

        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=60000)

            page.wait_for_timeout(4000)

        except Exception:
            continue

        soup = BeautifulSoup(page.content(), "html.parser")

        result_links = soup.select("a.gs-title")

        if not result_links:
            break

        found_on_page = 0

        for link in result_links:

            href = link.get("href")

            if not href:
                continue

            if not href.startswith("https://metro.co.uk/"):
                continue

            if "/20" not in href:
                continue

            date_from_url = _extract_date_from_url(href)

            if not date_from_url:
                continue

            if not _is_date_in_range(
                date_from_url,
                start_date,
                end_date,
            ):
                continue

            collected_urls.add(href)
            found_on_page += 1

        # If no matching links found on this page,
        # likely past date range already
        if found_on_page == 0 and page_num > 2:
            break

        time.sleep(1)

    return list(collected_urls)


# =========================
# Article Scraping Logic
# =========================

def _extract_article_content(soup: BeautifulSoup) -> str | None:
    """
    Metro shopping articles split content into many sections/cards.
    This function aggressively collects all readable paragraph-like text
    and merges it into one long clean paragraph.
    """

    content_parts = []

    article = (
        soup.select_one("article")
        or soup.select_one("main")
        or soup.body
    )

    if not article:
        return None

    selectors = [
        "p",
        "h2",
        "h3",
        "li",
    ]

    seen = set()

    for selector in selectors:

        for el in article.select(selector):

            text = _clean_text(el.get_text(" ", strip=True))

            if not text:
                continue

            if len(text) < 20:
                continue

            lower = text.lower()

            # Skip junk/common UI text
            skip_patterns = [
                "share this article",
                "follow metro",
                "sign up",
                "read more",
                "got a story",
                "metro.co.uk",
                "advertisement",
                "privacy policy",
                "cookie policy",
            ]

            if any(pattern in lower for pattern in skip_patterns):
                continue

            if text in seen:
                continue

            seen.add(text)
            content_parts.append(text)

    if not content_parts:
        return None

    return "\n\n".join(content_parts)


def _scrape_article(page, url: str) -> dict | None:

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)

        page.wait_for_timeout(3000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title
        title = None

        meta_title = soup.find("meta", property="og:title")

        if meta_title:
            title = meta_title.get("content")

        if not title and soup.title:
            title = soup.title.get_text(strip=True)

        title = _clean_text(title)

        # Published Date
        published_date = None

        # Best source: JSON data in metro.pageData
        scripts = soup.find_all("script")

        for script in scripts:

            script_text = script.string or script.get_text()

            if "pubDateIso8601" in script_text:

                match = re.search(
                    r'"pubDateIso8601":"([^"]+)"',
                    script_text,
                )

                if match:
                    published_date = match.group(1)
                    break

        if not published_date:
            published_date = _extract_date_from_url(url)

        # Author
        author = None

        author_meta = soup.find("meta", attrs={"name": "author"})

        if author_meta:
            author = author_meta.get("content")

        if not author:

            match = re.search(
                r'"author":"([^"]+)"',
                page.content(),
            )

            if match:
                author = match.group(1)

        author = _clean_text(author)

        # Content
        content = _extract_article_content(soup)

        return {
            "source": "metro",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


# =========================
# Internal Scraper Function
# =========================

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:

    results = []

    with sync_playwright() as p:

        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 900},
        )

        page = context.new_page()

        try:

            urls = _collect_article_links(
                page=page,
                query=query,
                start_date=start_date,
                end_date=end_date,
            )

            for url in urls:

                try:

                    article = _scrape_article(page, url)

                    if not article:
                        continue

                    results.append(article)

                except Exception:
                    continue

        except Exception:
            return []

        finally:
            browser.close()

    return results


# =========================
# Public Entrypoint
# =========================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs,
) -> list[dict]:

    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    try:
        return _run_scraper(
            start_date=start_date,
            end_date=end_date,
            query=query,
            headless=headless,
        )
    except Exception:
        return []


# =========================
# Optional Local Test
# =========================

if __name__ == "__main__":

    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0]["title"])
        print(data[0]["url"])

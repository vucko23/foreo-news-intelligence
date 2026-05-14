from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urljoin, quote_plus

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.cosmopolitan.com"
SEARCH_URL = "https://www.cosmopolitan.com/search?q={query}"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def _clean_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.split())
    return cleaned if cleaned else None


def _parse_date(date_str: str | None) -> str | None:
    if not date_str:
        return None
    try:
        cleaned = re.sub(r"Published:\s*|Updated:\s*", "", date_str).strip()
        for fmt in ["%b %d, %Y", "%B %d, %Y"]:
            try:
                return datetime.strptime(cleaned, fmt).isoformat()
            except Exception:
                continue
    except Exception:
        return None
    return None


def _collect_article_links(page, query: str) -> list[str]:
    search_url = SEARCH_URL.format(query=quote_plus(query))
    page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)

    soup = BeautifulSoup(page.content(), "html.parser")
    links = soup.select('a[href*="/style-beauty/"], a[href*="/beauty/"]')

    seen = set()
    urls = []

    for link in links:
        href = link.get("href")
        if not href:
            continue
        absolute_url = urljoin(BASE_URL, href)
        if absolute_url in seen:
            continue
        if absolute_url.endswith("/style-beauty/beauty/") or absolute_url.endswith("/style-beauty/fashion/"):
            continue
        seen.add(absolute_url)
        urls.append(absolute_url)

    return urls


def _scrape_article(page, url: str, start_date: datetime, end_date: datetime) -> dict | None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)

        if "foreo" not in page.inner_text("body").lower():
            return None

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title
        title = None
        title_tag = soup.select_one("h1")
        if title_tag:
            title = _clean_text(title_tag.get_text())

        # Date
        published_date = None
        time_tag = soup.select_one("time")
        if time_tag:
            published_date = time_tag.get("datetime") or _parse_date(time_tag.get_text())

        # Date filter
        if published_date:
            try:
                dt = datetime.fromisoformat(published_date.replace("Z", "+00:00"))
                dt_naive = dt.replace(tzinfo=None)
                if not (start_date <= dt_naive <= end_date):
                    return None
            except Exception:
                pass

        # Author
        author = None
        for sel in ['[rel="author"]', '[class*="author"]', '[class*="byline"]']:
            el = soup.select_one(sel)
            if el:
                author = _clean_text(el.get_text())
                break

        # Content
        content = None
        paragraphs = []
        for sel in ["article", '[class*="article-body"]', '[class*="body-content"]', "main"]:
            container = soup.select_one(sel)
            if container:
                for p in container.select("p"):
                    text = _clean_text(p.get_text(" ", strip=True))
                    if text and len(text) > 30:
                        paragraphs.append(text)
                if paragraphs:
                    break

        if paragraphs:
            content = "\n\n".join(paragraphs)

        return {
            "source": "cosmopolitan",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content[:3000] if content else None,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])
    articles = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
            )
            page = context.new_page()

            try:
                links = _collect_article_links(page, query)

                for link in links:
                    try:
                        article = _scrape_article(page, link, start_date, end_date)
                        if article:
                            articles.append(article)
                    except Exception:
                        continue

            finally:
                browser.close()

    except Exception:
        return []

    return articles


if __name__ == "__main__":
    import json
    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )
    print(f"Collected {len(data)} articles")
    if data:
        print(json.dumps(data[0], indent=2, ensure_ascii=False))

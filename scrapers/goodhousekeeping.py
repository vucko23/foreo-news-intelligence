from datetime import datetime
from urllib.parse import urljoin, quote_plus

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://www.goodhousekeeping.com"
SEARCH_URL = "https://www.goodhousekeeping.com/search/?q={query}&sort=Most+Recent"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# =========================================================
# Helper Functions
# =========================================================

def _parse_date(date_str: str) -> str | None:
    """
    Convert date strings like 'Apr 26, 2026' to ISO format.
    """
    if not date_str:
        return None

    date_str = date_str.strip()

    formats = [
        "%b %d, %Y",
        "%B %d, %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).isoformat()
        except Exception:
            continue

    return None


def _safe_text(element) -> str | None:
    if not element:
        return None

    text = element.get_text(" ", strip=True)
    return text if text else None


def _build_article(
    title: str | None,
    url: str,
    published_date: str | None,
    author: str | None,
    content: str | None,
) -> dict:
    return {
        "source": "goodhousekeeping",
        "title": title,
        "url": url,
        "published_date": published_date,
        "author": author,
        "content": content,
        "summary": None,
        "keywords": [],
        "scraped_at": datetime.utcnow().isoformat(),
    }


# =========================================================
# Link Collection Logic
# =========================================================

def _collect_article_links(page, query: str) -> list[dict]:
    """
    Collect article metadata from search results.
    """
    encoded_query = quote_plus(query)
    search_url = SEARCH_URL.format(query=encoded_query)

    page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)

    soup = BeautifulSoup(page.content(), "html.parser")

    results = []
    seen_urls = set()

    cards = soup.select('a[href*="/"]')

    for card in cards:
        try:
            href = card.get("href")

            if not href:
                continue

            if "/search/" in href:
                continue

            absolute_url = urljoin(BASE_URL, href)

            if absolute_url in seen_urls:
                continue

            title_el = card.select_one(
                '[data-theme-key="custom-item-title-text"]'
            )

            if not title_el:
                continue

            title = _safe_text(title_el)

            if not title:
                continue

            date_el = card.select_one(
                '[data-theme-key="custom-item-publish-date"]'
            )

            published_date = _parse_date(
                _safe_text(date_el) or ""
            )

            author_el = card.select_one(
                '[data-theme-key="by-line-name"]'
            )

            author = _safe_text(author_el)

            results.append({
                "title": title,
                "url": absolute_url,
                "published_date": published_date,
                "author": author,
            })

            seen_urls.add(absolute_url)

        except Exception:
            continue

    return results


# =========================================================
# Article Scraping Logic
# =========================================================

def _extract_article_content(soup: BeautifulSoup) -> str | None:
    """
    Extract readable article content.
    """
    selectors = [
        'div[data-testid="Body"]',
        "article",
        ".article-body",
        ".body-content",
        '[class*="article-body"]',
    ]

    for selector in selectors:
        container = soup.select_one(selector)

        if not container:
            continue

        paragraphs = []

        for p in container.select("p"):
            text = p.get_text(" ", strip=True)

            if text and len(text) > 30:
                paragraphs.append(text)

        if paragraphs:
            return "\n\n".join(paragraphs)

    return None


def _scrape_article(page, article_meta: dict) -> dict | None:
    """
    Scrape a single article page.
    """
    try:
        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(2500)

        soup = BeautifulSoup(page.content(), "html.parser")

        title = article_meta.get("title")

        if not title:
            title_tag = soup.find("h1")
            title = _safe_text(title_tag)

        author = article_meta.get("author")

        if not author:
            author_selectors = [
                '[rel="author"]',
                '[data-testid="Byline"]',
                '[class*="author"]',
            ]

            for selector in author_selectors:
                author_el = soup.select_one(selector)

                if author_el:
                    author = _safe_text(author_el)
                    break

        published_date = article_meta.get("published_date")

        if not published_date:
            time_el = soup.find("time")

            if time_el:
                datetime_attr = time_el.get("datetime")

                if datetime_attr:
                    published_date = datetime_attr

        content = _extract_article_content(soup)

        return _build_article(
            title=title,
            url=article_meta["url"],
            published_date=published_date,
            author=author,
            content=content,
        )

    except Exception:
        return None


# =========================================================
# Internal Scraper Function
# =========================================================

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:
    articles = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 900},
        )

        page = context.new_page()

        try:
            article_links = _collect_article_links(page, query)

            for article_meta in article_links:
                try:
                    published_date = article_meta.get("published_date")

                    if published_date:
                        try:
                            article_dt = datetime.fromisoformat(
                                published_date
                            )

                            if article_dt < start_date:
                                continue

                            if article_dt > end_date:
                                continue

                        except Exception:
                            pass

                    article = _scrape_article(page, article_meta)

                    if article:
                        articles.append(article)

                except Exception:
                    continue

        except Exception:
            browser.close()
            return []

        browser.close()

    return articles


# =========================================================
# Public Entrypoint
# =========================================================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> list[dict]:
    """
    Public scraper entrypoint used by orchestrator.
    """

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


# =========================================================
# Local Testing
# =========================================================

if __name__ == "__main__":
    import json

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="pizza",  # Test query
        headless=True,
    )

    print(f"Collected {len(data)} articles")

    for article in data[:3]:
        print("\n" + "=" * 80)
        print(json.dumps(article, indent=2, ensure_ascii=False))

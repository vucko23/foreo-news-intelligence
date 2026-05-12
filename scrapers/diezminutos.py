from datetime import datetime
from typing import List, Dict, Optional
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup


BASE_URL = "https://www.diezminutos.es"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# =========================================================
# Helper Functions
# =========================================================

def _parse_date(date_str: str) -> Optional[datetime]:
    """
    Parse dates in format DD/MM/YYYY
    """
    try:
        return datetime.strptime(date_str.strip(), "%d/%m/%Y")
    except Exception:
        return None


def _clean_text(text: Optional[str]) -> Optional[str]:
    if not text:
        return None

    cleaned = " ".join(text.split())
    return cleaned if cleaned else None


def _extract_article_content(soup: BeautifulSoup) -> Optional[str]:
    """
    Extract readable article content from the page.
    """

    selectors = [
        'div[data-article-body="true"]',
        'article',
        '.article-body',
        '.entry-content',
        '[data-testid="Body"]',
    ]

    for selector in selectors:
        container = soup.select_one(selector)

        if not container:
            continue

        paragraphs = []

        for p in container.find_all("p"):
            text = _clean_text(p.get_text(" ", strip=True))

            if text and len(text) > 20:
                paragraphs.append(text)

        if paragraphs:
            return "\n\n".join(paragraphs)

    return None


# =========================================================
# Link Collection Logic
# =========================================================

def _collect_article_links(
    page,
    start_date: datetime,
    end_date: datetime,
) -> List[Dict]:
    """
    Collect article metadata from search results.
    """

    collected = []

    soup = BeautifulSoup(page.content(), "html.parser")

    cards = soup.select('a[href*="/"]')

    seen_urls = set()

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
                'span[data-theme-key="custom-item-title-text"]'
            )

            if not title_el:
                continue

            title = _clean_text(title_el.get_text(strip=True))

            date_el = card.select_one(
                'div[data-theme-key="custom-item-publish-date"]'
            )

            published_date = None
            published_dt = None

            if date_el:
                published_date = _clean_text(date_el.get_text(strip=True))
                published_dt = _parse_date(published_date)

            # Skip if date cannot be parsed
            if not published_dt:
                continue

            # Filter by requested date range
            if published_dt < start_date or published_dt > end_date:
                continue

            author_el = card.select_one(
                'span[data-theme-key="by-line-name"]'
            )

            author = (
                _clean_text(author_el.get_text(strip=True))
                if author_el
                else None
            )

            collected.append({
                "url": absolute_url,
                "title": title,
                "published_date": published_dt.isoformat(),
                "author": author,
            })

            seen_urls.add(absolute_url)

        except Exception:
            continue

    return collected


# =========================================================
# Article Scraping Logic
# =========================================================

def _scrape_article(page, metadata: Dict) -> Optional[Dict]:
    """
    Scrape individual article page.
    """

    try:
        page.goto(
            metadata["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(2000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title fallback
        title = metadata.get("title")

        if not title:
            title_tag = soup.find("h1")
            title = _clean_text(title_tag.get_text()) if title_tag else None

        # Author fallback
        author = metadata.get("author")

        if not author:
            author_selectors = [
                '[rel="author"]',
                '.author',
                '[data-testid="Author"]',
            ]

            for selector in author_selectors:
                author_el = soup.select_one(selector)

                if author_el:
                    author = _clean_text(author_el.get_text())
                    break

        content = _extract_article_content(soup)

        return {
            "source": "diezminutos",
            "title": title,
            "url": metadata["url"],
            "published_date": metadata.get("published_date"),
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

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
) -> List[Dict]:

    results = []

    search_url = f"{BASE_URL}/search/?q={query}"

    try:
        with sync_playwright() as p:

            browser = p.chromium.launch(headless=headless)

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 900},
            )

            page = context.new_page()

            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(3000)

            articles = _collect_article_links(
                page,
                start_date,
                end_date,
            )

            for metadata in articles:

                try:
                    article_data = _scrape_article(page, metadata)

                    if article_data:
                        results.append(article_data)

                except Exception:
                    continue

            browser.close()

    except Exception:
        return []

    return results


# =========================================================
# Public scrape() Entrypoint
# =========================================================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> List[Dict]:

    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# =========================================================
# Optional Local Testing
# =========================================================

if __name__ == "__main__":

    data = scrape(
        start_date=datetime(2018, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    for item in data[:3]:
        print(item)

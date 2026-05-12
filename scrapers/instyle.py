from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.instyle.com"
SEARCH_URL = "https://www.instyle.com/search?q={query}"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# =========================
# Helper Functions
# =========================

def _parse_date(date_text: str) -> datetime | None:
    """
    Parse dates like:
    'Updated on May 3, 2026 @ 12:47PM'
    """
    if not date_text:
        return None

    try:
        cleaned = (
            date_text.replace("Updated on ", "")
            .replace("Published on ", "")
            .strip()
        )

        return datetime.strptime(cleaned, "%B %d, %Y @ %I:%M%p")
    except Exception:
        return None


def _clean_text(text: str | None) -> str | None:
    if not text:
        return None

    cleaned = " ".join(text.split())
    return cleaned if cleaned else None


def _extract_article_content(soup: BeautifulSoup) -> str | None:
    paragraphs = []

    content_root = soup.select_one("article")

    if not content_root:
        return None

    for p in content_root.select("p"):
        text = _clean_text(p.get_text(" ", strip=True))

        if not text:
            continue

        if len(text) < 30:
            continue

        paragraphs.append(text)

    if not paragraphs:
        return None

    return "\n\n".join(paragraphs)


# =========================
# Link Collection Logic
# =========================

def _collect_article_links(page, start_date: datetime) -> list[str]:
    """
    Collect article links from search results.
    Search results are ordered newest -> oldest.
    Stop once articles become older than start_date.
    """

    collected_links = []
    seen = set()

    page.wait_for_timeout(3000)

    soup = BeautifulSoup(page.content(), "html.parser")

    cards = soup.select("a.mntl-card")

    for card in cards:
        try:
            href = card.get("href")

            if not href:
                continue

            url = urljoin(BASE_URL, href)

            if url in seen:
                continue

            seen.add(url)
            collected_links.append(url)

        except Exception:
            continue

    return collected_links


# =========================
# Article Scraping Logic
# =========================

def _scrape_article(page, url: str, start_date: datetime, end_date: datetime) -> dict | None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title
        title = None
        title_el = soup.select_one("h1.article-heading")

        if title_el:
            title = _clean_text(title_el.get_text(strip=True))

        # Author
        author = None
        author_el = soup.select_one(".mntl-attribution__item-name")

        if author_el:
            author = _clean_text(author_el.get_text(strip=True))

        # Published Date
        published_date = None
        date_el = soup.select_one(".mntl-attribution__item-date")

        if date_el:
            raw_date = _clean_text(date_el.get_text(strip=True))
            parsed_date = _parse_date(raw_date)

            if parsed_date:
                # Stop condition
                if parsed_date < start_date:
                    return "STOP"

                if parsed_date > end_date:
                    return None

                published_date = parsed_date.isoformat()

        # Content
        content = _extract_article_content(soup)

        article = {
            "source": "instyle",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

        return article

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

    articles = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )

        page = context.new_page()

        try:
            search_url = SEARCH_URL.format(query=query)

            page.goto(search_url, wait_until="domcontentloaded", timeout=60000)

            page.wait_for_selector("a.mntl-card", timeout=15000)

        except Exception:
            browser.close()
            return []

        article_links = _collect_article_links(page, start_date)

        for url in article_links:
            try:
                result = _scrape_article(
                    page=page,
                    url=url,
                    start_date=start_date,
                    end_date=end_date,
                )

                # Stop scanning older articles
                if result == "STOP":
                    break

                if result:
                    articles.append(result)

            except Exception:
                continue

        browser.close()

    return articles


# =========================
# Public scrape() Entrypoint
# =========================

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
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
# Local Test
# =========================

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow(),
    )

    print(f"Collected {len(data)} articles")

    for article in data:
        print(article)

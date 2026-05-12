from datetime import datetime
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

DEFAULT_CONFIG = {
    "query": "FOREO",
    "headless": True,
}

BASE_URL = "https://www.revistavanityfair.es"
SOURCE_NAME = "revistavanityfair"


# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------

def parse_spanish_date(date_text: str) -> str | None:
    """
    Convert Spanish date text into ISO format.
    Example:
    '12 de enero de 2026' -> '2026-01-12T00:00:00'
    """
    if not date_text:
        return None

    months = {
        "enero": 1,
        "febrero": 2,
        "marzo": 3,
        "abril": 4,
        "mayo": 5,
        "junio": 6,
        "julio": 7,
        "agosto": 8,
        "septiembre": 9,
        "octubre": 10,
        "noviembre": 11,
        "diciembre": 12,
    }

    try:
        parts = date_text.lower().strip().split(" de ")

        if len(parts) != 3:
            return None

        day = int(parts[0])
        month = months.get(parts[1])
        year = int(parts[2])

        if not month:
            return None

        dt = datetime(year, month, day)
        return dt.isoformat()

    except Exception:
        return None


def build_search_url(query: str) -> str:
    encoded_query = quote(query)
    return (
        f"https://www.revistavanityfair.es/search"
        f"?q={encoded_query}&sort=publishdate+desc"
    )


def create_browser_context(browser):
    return browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1440, "height": 900},
        locale="es-ES",
    )


# ---------------------------------------------------------
# Link Collection Logic
# ---------------------------------------------------------

def collect_article_links(page, start_date: datetime, end_date: datetime) -> list[dict]:
    collected = []
    seen_urls = set()

    max_scrolls = 5

    for _ in range(max_scrolls):
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(2000)

    soup = BeautifulSoup(page.content(), "html.parser")

    cards = soup.select("div.summary-item")

    for card in cards:
        try:
            link_tag = card.select_one("a.summary-item__hed-link")

            if not link_tag:
                continue

            href = link_tag.get("href")

            if not href:
                continue

            article_url = urljoin(BASE_URL, href)

            if article_url in seen_urls:
                continue

            seen_urls.add(article_url)

            date_tag = card.select_one("time.summary-item__publish-date")
            published_iso = None

            if date_tag:
                published_iso = parse_spanish_date(date_tag.get_text(strip=True))

            if published_iso:
                try:
                    published_dt = datetime.fromisoformat(published_iso)

                    if published_dt < start_date or published_dt > end_date:
                        continue

                except Exception:
                    pass

            collected.append(
                {
                    "url": article_url,
                    "published_date": published_iso,
                }
            )

        except Exception:
            continue

    return collected


# ---------------------------------------------------------
# Article Scraping Logic
# ---------------------------------------------------------

def scrape_article(context, article_info: dict) -> dict | None:
    page = None

    try:
        page = context.new_page()

        page.goto(
            article_info["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(3000)

        soup = BeautifulSoup(page.content(), "html.parser")

        title = None
        author = None
        content = None

        # Title
        title_tag = soup.find("h1")

        if title_tag:
            title = title_tag.get_text(" ", strip=True)

        # Author
        author_selectors = [
            '[data-testid="BylineName"]',
            ".byline__name",
            "a[rel='author']",
        ]

        for selector in author_selectors:
            author_tag = soup.select_one(selector)

            if author_tag:
                author = author_tag.get_text(" ", strip=True)
                author = author.replace("Por ", "").strip()
                break

        # Content
        paragraphs = []

        content_selectors = [
            '[data-testid="BodyWrapper"] p',
            ".body__inner-container p",
            "article p",
        ]

        for selector in content_selectors:
            p_tags = soup.select(selector)

            if p_tags:
                for p in p_tags:
                    text = p.get_text(" ", strip=True)

                    if text and len(text) > 30:
                        paragraphs.append(text)

                if paragraphs:
                    break

        if paragraphs:
            content = "\n".join(paragraphs)

        return {
            "source": SOURCE_NAME,
            "title": title,
            "url": article_info["url"],
            "published_date": article_info.get("published_date"),
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None

    finally:
        if page:
            try:
                page.close()
            except Exception:
                pass


# ---------------------------------------------------------
# Internal Scraper Function
# ---------------------------------------------------------

def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:

    results = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
            )

            context = create_browser_context(browser)

            page = context.new_page()

            search_url = build_search_url(query)

            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(5000)

            article_links = collect_article_links(
                page=page,
                start_date=start_date,
                end_date=end_date,
            )

            for article_info in article_links:
                try:
                    article_data = scrape_article(context, article_info)

                    if article_data:
                        results.append(article_data)

                except Exception:
                    continue

            try:
                page.close()
            except Exception:
                pass

            browser.close()

    except Exception:
        return []

    return results


# ---------------------------------------------------------
# Public scrape() Entrypoint
# ---------------------------------------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# ---------------------------------------------------------
# Optional Local Testing
# ---------------------------------------------------------

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow(),
        query="FOREO",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    for article in data[:3]:
        print(article)

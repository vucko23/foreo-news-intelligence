from datetime import datetime
from urllib.parse import quote

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


SOURCE_NAME = "elconfidencial"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------

def parse_search_date(date_text: str) -> datetime | None:
    """
    Parse dates like:
    (28.04.2023)
    """
    try:
        cleaned = date_text.strip().replace("(", "").replace(")", "")
        return datetime.strptime(cleaned, "%d.%m.%Y")
    except Exception:
        return None


def normalize_url(url: str) -> str:
    if not url:
        return ""

    if url.startswith("http"):
        return url

    return f"https://www.elconfidencial.com{url}"


def is_date_in_range(
    published_date: datetime | None,
    start_date: datetime,
    end_date: datetime,
) -> bool:
    if not published_date:
        return False

    return start_date <= published_date <= end_date


# ---------------------------------------------------------
# Link Collection Logic
# ---------------------------------------------------------

def collect_article_links(
    page,
    query: str,
    start_date: datetime,
    end_date: datetime,
    max_pages: int = 10,
) -> list[dict]:
    """
    Collect article links and metadata from search results.
    """

    collected = []
    seen_urls = set()

    encoded_query = quote(query)

    for page_number in range(1, max_pages + 1):
        search_url = (
            f"https://www.elconfidencial.com/"
            f"buscar/2-6-1-3/0/{page_number}/10/desc/{encoded_query}/"
        )

        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
        except Exception:
            continue

        soup = BeautifulSoup(page.content(), "html.parser")

        result_cards = soup.select("div.new-found")

        if not result_cards:
            continue

        for card in result_cards:
            try:
                title_element = card.select_one("h2.new-title a")

                if not title_element:
                    continue

                url = normalize_url(title_element.get("href"))
                title = title_element.get_text(strip=True)

                if not url or url in seen_urls:
                    continue

                time_element = card.select_one("time")

                published_dt = None
                published_iso = None

                if time_element:
                    published_dt = parse_search_date(
                        time_element.get_text(strip=True)
                    )

                    if published_dt:
                        published_iso = published_dt.isoformat()

                if not is_date_in_range(
                    published_dt,
                    start_date,
                    end_date,
                ):
                    continue

                seen_urls.add(url)

                collected.append(
                    {
                        "url": url,
                        "title": title,
                        "published_date": published_iso,
                    }
                )

            except Exception:
                continue

    return collected


# ---------------------------------------------------------
# Article Scraping Logic
# ---------------------------------------------------------

def scrape_article(page, article_data: dict) -> dict | None:
    """
    Scrape full article content from El Confidencial articles.
    """

    try:
        url = article_data["url"]

        page.goto(url, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(5000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # -------------------------------------------------
        # Title
        # -------------------------------------------------

        title = article_data.get("title")

        if not title:
            title_selectors = [
                "h1",
                '[data-testid="headline"]',
                ".headline",
            ]

            for selector in title_selectors:
                title_element = soup.select_one(selector)

                if title_element:
                    title = title_element.get_text(strip=True)

                    if title:
                        break

        # -------------------------------------------------
        # Author
        # -------------------------------------------------

        author = None

        author_selectors = [
            '[rel="author"]',
            '[itemprop="author"]',
            ".author-name",
            ".article-author",
            ".firma",
            ".news-author",
            ".byline",
        ]

        for selector in author_selectors:
            author_element = soup.select_one(selector)

            if author_element:
                author = author_element.get_text(" ", strip=True)

                if author:
                    break

        # -------------------------------------------------
        # Published Date
        # -------------------------------------------------

        published_date = article_data.get("published_date")

        if not published_date:
            time_element = soup.select_one("time")

            if time_element:
                published_date = (
                    time_element.get("datetime")
                    or time_element.get_text(strip=True)
                )

        # -------------------------------------------------
        # Content Extraction
        # -------------------------------------------------

        content = None

        content_selectors = [
            '[itemprop="articleBody"]',
            "article",
            ".article-body",
            ".news-body",
            ".body-content",
            ".content-body",
            ".newsType__content",
            ".text",
        ]

        paragraphs = []

        for selector in content_selectors:
            container = soup.select_one(selector)

            if not container:
                continue

            p_tags = container.find_all("p")

            for p in p_tags:
                text = p.get_text(" ", strip=True)

                # Remove tiny/noisy fragments
                if text and len(text) > 40:
                    paragraphs.append(text)

            if paragraphs:
                break

        # -------------------------------------------------
        # Fallback Strategy
        # -------------------------------------------------

        if not paragraphs:
            all_paragraphs = soup.find_all("p")

            for p in all_paragraphs:
                text = p.get_text(" ", strip=True)

                if (
                    text
                    and len(text) > 60
                    and "cookies" not in text.lower()
                    and "suscríbete" not in text.lower()
                    and "publicidad" not in text.lower()
                ):
                    paragraphs.append(text)

        if paragraphs:
            content = "\n\n".join(paragraphs)

        return {
            "source": SOURCE_NAME,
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


# ---------------------------------------------------------
# Internal Scraper
# ---------------------------------------------------------

def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:
    """
    Internal scraper execution.
    """

    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
            ],
        )

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 768},
        )

        page = context.new_page()

        try:
            article_links = collect_article_links(
                page=page,
                query=query,
                start_date=start_date,
                end_date=end_date,
            )

            if not article_links:
                browser.close()
                return []

            for article_data in article_links:
                try:
                    article = scrape_article(page, article_data)

                    if article:
                        results.append(article)

                except Exception:
                    continue

        except Exception:
            browser.close()
            return []

        browser.close()

    return results


# ---------------------------------------------------------
# Public Entrypoint
# ---------------------------------------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    """
    Public scraper entrypoint used by orchestrator.
    """

    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    try:
        return run_scraper(
            start_date=start_date,
            end_date=end_date,
            query=query,
            headless=headless,
        )
    except Exception:
        return []


# ---------------------------------------------------------
# Local Testing
# ---------------------------------------------------------

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=True,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0])

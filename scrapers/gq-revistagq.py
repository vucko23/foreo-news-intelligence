from datetime import datetime
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.revistagq.com"
SOURCE_NAME = "revistagq"

DEFAULT_CONFIG = {
    "query": "FOREO",
    "headless": True,
}


# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------

MONTHS_ES = {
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


def parse_spanish_date(date_str: str) -> datetime | None:
    """
    Converts Spanish date strings like:
    '16 de marzo de 2026'
    into datetime objects.
    """
    try:
        parts = date_str.lower().strip().split(" de ")

        if len(parts) != 3:
            return None

        day = int(parts[0])
        month = MONTHS_ES.get(parts[1])
        year = int(parts[2])

        if not month:
            return None

        return datetime(year, month, day)

    except Exception:
        return None


def clean_text(text: str | None) -> str | None:
    if not text:
        return None

    cleaned = " ".join(text.split()).strip()
    return cleaned if cleaned else None


# ---------------------------------------------------------
# Link Collection Logic
# ---------------------------------------------------------

def collect_article_links(page, query: str, start_date: datetime, end_date: datetime) -> list[dict]:
    """
    Collect article links from search results.
    """

    collected = []
    seen_urls = set()

    encoded_query = quote(query)
    search_url = (
        f"{BASE_URL}/search?q={encoded_query}&sort=publishdate+desc"
    )

    try:
        page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)

        # Small controlled scrolling
        for _ in range(5):
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(2000)

        soup = BeautifulSoup(page.content(), "html.parser")

        cards = soup.select("div[class*='SummaryItemWrapper']")

        for card in cards:
            try:
                link_tag = card.select_one(
                    "a[class*='summary-item__hed-link']"
                )

                if not link_tag:
                    continue

                href = link_tag.get("href")

                if not href:
                    continue

                article_url = urljoin(BASE_URL, href)

                if article_url in seen_urls:
                    continue

                title_tag = card.select_one(
                    "h2[data-testid='SummaryItemHed']"
                )

                title = clean_text(title_tag.get_text()) if title_tag else None

                date_tag = card.select_one(
                    "time[class*='summary-item__publish-date']"
                )

                date_text = clean_text(
                    date_tag.get_text()
                ) if date_tag else None

                parsed_date = (
                    parse_spanish_date(date_text)
                    if date_text
                    else None
                )

                if parsed_date:
                    if parsed_date < start_date:
                        # Since results are already descending by date,
                        # we can stop early.
                        break

                    if parsed_date > end_date:
                        continue

                collected.append(
                    {
                        "url": article_url,
                        "title": title,
                        "published_date": (
                            parsed_date.isoformat()
                            if parsed_date
                            else None
                        ),
                    }
                )

                seen_urls.add(article_url)

            except Exception:
                continue

    except Exception:
        return []

    return collected


# ---------------------------------------------------------
# Article Scraping Logic
# ---------------------------------------------------------

def scrape_article(page, article_meta: dict) -> dict | None:
    """
    Scrape a single article page.
    """

    try:
        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(3000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title
        title = article_meta.get("title")

        if not title:
            title_tag = soup.find("h1")
            title = clean_text(title_tag.get_text()) if title_tag else None

        # Author
        author = None

        author_selectors = [
            "[data-testid='BylineName']",
            "a[rel='author']",
            ".byline__name",
        ]

        for selector in author_selectors:
            author_tag = soup.select_one(selector)

            if author_tag:
                author = clean_text(author_tag.get_text())
                if author:
                    author = author.replace("Por ", "").strip()
                    break

        # Content
        content = None

        paragraphs = []

        article_body = soup.select_one("div[class*='body__inner-container']")

        if not article_body:
            article_body = soup.select_one("article")

        if article_body:
            p_tags = article_body.find_all("p")

            for p in p_tags:
                text = clean_text(p.get_text())

                if text and len(text) > 30:
                    paragraphs.append(text)

        if paragraphs:
            content = "\n\n".join(paragraphs)

        return {
            "source": SOURCE_NAME,
            "title": title,
            "url": article_meta["url"],
            "published_date": article_meta.get("published_date"),
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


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

            browser = p.chromium.launch(headless=headless)

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1440, "height": 900},
            )

            page = context.new_page()

            article_links = collect_article_links(
                page=page,
                query=query,
                start_date=start_date,
                end_date=end_date,
            )

            if not article_links:
                browser.close()
                return []

            for article_meta in article_links:
                try:
                    article = scrape_article(page, article_meta)

                    if article:
                        results.append(article)

                except Exception:
                    continue

            browser.close()

    except Exception:
        return []

    return results


# ---------------------------------------------------------
# Public scrape() Entrypoint
# ---------------------------------------------------------

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs,
) -> list[dict]:

    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# ---------------------------------------------------------
# Local Testing
# ---------------------------------------------------------

if __name__ == "__main__":

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="FOREO",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0])

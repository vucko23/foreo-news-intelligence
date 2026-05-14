from datetime import datetime
from urllib.parse import urljoin, quote_plus

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://forbes.es"
SOURCE_NAME = "forbeses"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------
def clean_text(text: str | None) -> str | None:
    if not text:
        return None

    cleaned = " ".join(text.split())
    return cleaned if cleaned else None


def parse_date(date_str: str | None) -> datetime | None:
    if not date_str:
        return None

    try:
        # Example:
        # 2026-01-07T08:08:05+01:00
        return datetime.fromisoformat(date_str)
    except Exception:
        return None


from datetime import timezone


def is_date_in_range(
    published_date: datetime | None,
    start_date: datetime,
    end_date: datetime,
) -> bool:
    if not published_date:
        return True

    # Convert everything to naive UTC
    if published_date.tzinfo is not None:
        published_date = published_date.astimezone(
            timezone.utc
        ).replace(tzinfo=None)

    if start_date.tzinfo is not None:
        start_date = start_date.astimezone(
            timezone.utc
        ).replace(tzinfo=None)

    if end_date.tzinfo is not None:
        end_date = end_date.astimezone(
            timezone.utc
        ).replace(tzinfo=None)

    return start_date <= published_date <= end_date


# ---------------------------------------------------------
# Link Collection Logic
# ---------------------------------------------------------
def collect_article_links(page, query: str) -> list[str]:
    search_url = f"{BASE_URL}/?s={quote_plus(query)}"

    try:
        page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
    except Exception:
        return []

    links = set()

    try:
        soup = BeautifulSoup(page.content(), "html.parser")

        # Main selector observed in provided HTML snippet:
        # h2.entry-title a[href]
        for anchor in soup.select("h2.entry-title a[href]"):
            href = anchor.get("href")

            if not href:
                continue

            absolute_url = urljoin(BASE_URL, href)

            if absolute_url.startswith(BASE_URL):
                links.add(absolute_url)

    except Exception:
        return []

    return list(links)


# ---------------------------------------------------------
# Article Scraping Logic
# ---------------------------------------------------------
def scrape_article(
    context,
    url: str,
    start_date: datetime,
    end_date: datetime,
) -> dict | None:
    page = context.new_page()

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)

        soup = BeautifulSoup(page.content(), "html.parser")

        # Title
        title_element = soup.select_one("h1.entry-title")
        title = clean_text(title_element.get_text()) if title_element else None

        # Author
        author_element = soup.select_one(".byline .author a")
        author = (
            clean_text(author_element.get_text())
            if author_element
            else None
        )

        # Published date
        # Based on provided HTML snippet:
        # <time class="entry-date published" datetime="...">
        time_element = soup.select_one("time.entry-date.published")

        published_date = None
        published_dt = None

        if time_element:
            published_raw = time_element.get("datetime")

            if published_raw:
                published_dt = parse_date(published_raw)

                if published_dt:
                    published_date = published_dt.isoformat()

        # Filter by date range
        if published_dt and not is_date_in_range(
            published_dt,
            start_date,
            end_date,
        ):
            return None

        # Content
        content_wrapper = soup.select_one("div.entry-content")

        content = None

        if content_wrapper:
            paragraphs = []

            for p in content_wrapper.select("p"):
                text = clean_text(p.get_text(" ", strip=True))

                if text:
                    paragraphs.append(text)

            if paragraphs:
                content = "\n\n".join(paragraphs)

        article = {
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

        return article

    except Exception:
        return None

    finally:
        page.close()


# ---------------------------------------------------------
# Internal Scraper Function
# ---------------------------------------------------------
def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:
    articles = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                ],
            )

            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1400, "height": 900},
                locale="es-ES",
            )

            page = context.new_page()

            article_links = collect_article_links(page, query)

            for article_url in article_links:
                try:
                    article = scrape_article(
                        context=context,
                        url=article_url,
                        start_date=start_date,
                        end_date=end_date,
                    )

                    if article:
                        articles.append(article)

                except Exception:
                    # Skip failed article
                    continue

            browser.close()

    except Exception:
        return []

    return articles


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
# Optional Local Testing
# ---------------------------------------------------------
if __name__ == "__main__":
    from pprint import pprint

    print("\n==============================")
    print("RUNNING FORBES.ES SCRAPER")
    print("==============================")

    start_date = datetime(2022, 1, 1)
    end_date = datetime.utcnow()
    query = "foreo"

    print(f"Start Date : {start_date}")
    print(f"End Date   : {end_date}")
    print(f"Query      : {query}")
    print()

    # ---------------------------------------------------------
    # Debug: collect links separately
    # ---------------------------------------------------------
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,  # easier debugging
            args=["--disable-blink-features=AutomationControlled"],
        )

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1400, "height": 900},
            locale="es-ES",
        )

        page = context.new_page()

        print("Collecting article links...")
        links = collect_article_links(page, query)

        print(f"Found {len(links)} links\n")

        for idx, link in enumerate(links[:10], start=1):
            print(f"{idx}. {link}")

        print("\nStarting article scraping...\n")

        scraped_articles = []

        for idx, link in enumerate(links, start=1):
            print(f"[{idx}/{len(links)}] Scraping: {link}")

            try:
                article = scrape_article(
                    context=context,
                    url=link,
                    start_date=start_date,
                    end_date=end_date,
                )

                if article:
                    print("   SUCCESS")
                    print(f"   Title: {article['title']}")
                    print(f"   Published: {article['published_date']}")
                    print()

                    scraped_articles.append(article)

                else:
                    print("   SKIPPED (date/filter/error)\n")

            except Exception as e:
                print(f"   ERROR: {e}\n")

        browser.close()

    print("\n==============================")
    print(f"FINAL RESULT: {len(scraped_articles)} ARTICLES")
    print("==============================\n")

    if scraped_articles:
        pprint(scraped_articles[0])

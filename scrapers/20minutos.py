from datetime import datetime
from urllib.parse import urljoin, quote

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.20minutos.es"
SEARCH_URL = "https://www.20minutos.es/busqueda/?q={query}"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# ============================================================
# Helper Functions
# ============================================================

def clean_text(value: str | None) -> str | None:
    if not value:
        return None

    cleaned = " ".join(value.split())
    return cleaned if cleaned else None


def parse_date(date_str: str | None) -> str | None:
    """
    Attempts to convert:
    '10 mar 2026 - 15:00'
    into ISO format.
    """
    if not date_str:
        return None

    months = {
        "ene": 1,
        "feb": 2,
        "mar": 3,
        "abr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "ago": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dic": 12,
    }

    try:
        raw = clean_text(date_str.lower())

        # Example:
        # 10 mar 2026 - 15:00
        parts = raw.replace("-", " ").split()

        day = int(parts[0])
        month = months.get(parts[1][:3])
        year = int(parts[2])

        hour = 0
        minute = 0

        if len(parts) >= 4 and ":" in parts[3]:
            hour, minute = map(int, parts[3].split(":"))

        dt = datetime(year, month, day, hour, minute)
        return dt.isoformat()

    except Exception:
        return None


# ============================================================
# Link Collection Logic
# ============================================================

def collect_article_links(page, query: str, max_scrolls: int = 5) -> list[str]:
    search_url = SEARCH_URL.format(query=quote(query))

    page.goto(search_url, wait_until="domcontentloaded", timeout=60000)

    try:
        page.wait_for_selector("article.c-article", timeout=15000)
    except Exception:
        return []

    # Limited scrolling
    previous_height = 0

    for _ in range(max_scrolls):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(2000)

        current_height = page.evaluate("document.body.scrollHeight")

        if current_height == previous_height:
            break

        previous_height = current_height

    soup = BeautifulSoup(page.content(), "html.parser")

    article_links = set()

    articles = soup.select("article.c-article")

    for article in articles:
        anchor = article.select_one("h2.c-article__title a")

        if not anchor:
            continue

        href = anchor.get("href")

        if not href:
            continue

        absolute_url = urljoin(BASE_URL, href)

        # Filter invalid links
        if "/busqueda/" in absolute_url:
            continue

        article_links.add(absolute_url)

    return list(article_links)


# ============================================================
# Article Scraping Logic
# ============================================================

def scrape_article(page, url: str, start_date: datetime, end_date: datetime) -> dict | None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)

        try:
            page.wait_for_selector("h1", timeout=10000)
        except Exception:
            return None

        soup = BeautifulSoup(page.content(), "html.parser")

        # ----------------------------
        # Title
        # ----------------------------
        title = None

        title_tag = soup.select_one("h1")

        if title_tag:
            title = clean_text(title_tag.get_text())

        # ----------------------------
        # Published Date
        # ----------------------------
        published_date = None

        date_tag = soup.select_one("span.c-detail__date")

        if date_tag:
            published_date = parse_date(date_tag.get_text())

        # Filter by date range if parsed
        if published_date:
            try:
                parsed_dt = datetime.fromisoformat(published_date)

                if parsed_dt < start_date or parsed_dt > end_date:
                    return None

            except Exception:
                pass

        # ----------------------------
        # Author
        # ----------------------------
        author = None

        author_tag = soup.select_one(".c-detail__author a")

        if author_tag:
            author = clean_text(author_tag.get_text())
        else:
            fallback_author = soup.select_one(".c-article__signature")

            if fallback_author:
                author = clean_text(fallback_author.get_text())

        # ----------------------------
        # Content
        # ----------------------------
        content = None

        paragraphs = []

        content_container = soup.select_one("div.c-detail__body")

        if content_container:
            paragraph_tags = content_container.select("p.c-paragraph")

            for p in paragraph_tags:
                text = clean_text(p.get_text(" ", strip=True))

                if text:
                    paragraphs.append(text)

        if paragraphs:
            content = "\n\n".join(paragraphs)

        return {
            "source": "20minutos",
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


# ============================================================
# Internal Scraper
# ============================================================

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
                    "--no-sandbox",
                ],
            )

            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
                locale="es-ES",
            )

            page = context.new_page()

            links = collect_article_links(page, query=query)

            if not links:
                browser.close()
                return []

            for link in links:
                try:
                    article = scrape_article(
                        page=page,
                        url=link,
                        start_date=start_date,
                        end_date=end_date,
                    )

                    if article:
                        articles.append(article)

                except Exception:
                    continue

            browser.close()

    except Exception:
        return []

    return articles


# ============================================================
# Public Entrypoint
# ============================================================

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# ============================================================
# Optional Local Testing
# ============================================================

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0])

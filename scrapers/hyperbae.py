from datetime import datetime
from urllib.parse import quote

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}

BASE_URL = "https://hypebae.com"
SEARCH_URL = "https://hypebae.com/search?s={query}"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------

def _parse_date(date_str: str | None) -> datetime | None:
    if not date_str:
        return None

    date_str = date_str.strip()

    formats = [
        "%b %d, %Y",
        "%B %d, %Y",
        "%Y-%m-%d",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except Exception:
            continue

    return None


def _safe_text(element):
    if not element:
        return None

    text = element.get_text(" ", strip=True)
    return text or None


def _create_browser(headless: bool):
    playwright = sync_playwright().start()

    browser = playwright.chromium.launch(
        headless=headless,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
        ],
    )

    context = browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1440, "height": 900},
    )

    return playwright, browser, context


# ---------------------------------------------------------
# Link Collection Logic
# ---------------------------------------------------------

def _collect_article_links(
    page,
    start_date: datetime,
    end_date: datetime,
):
    article_links = []

    try:
        page.wait_for_selector("div.post-box-container", timeout=15000)
    except Exception:
        return []

    soup = BeautifulSoup(page.content(), "html.parser")

    posts = soup.select("div.post-box-container")

    seen_urls = set()

    for post in posts:
        try:
            link_tag = post.select_one("a.title")

            if not link_tag:
                continue

            url = link_tag.get("href")

            if not url:
                continue

            if url.startswith("/"):
                url = f"{BASE_URL}{url}"

            if url in seen_urls:
                continue

            seen_urls.add(url)

            date_tag = post.select_one("span.time time")
            date_text = _safe_text(date_tag)

            published_dt = _parse_date(date_text)

            if not published_dt:
                continue

            # Search results are descending by date
            if published_dt < start_date:
                break

            if start_date <= published_dt <= end_date:
                article_links.append(
                    {
                        "url": url,
                        "published_date": published_dt.strftime("%Y-%m-%d"),
                    }
                )

        except Exception:
            continue

    return article_links


# ---------------------------------------------------------
# Article Scraping Logic
# ---------------------------------------------------------

def _scrape_article(page, url: str, published_date: str | None):
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)

        soup = BeautifulSoup(page.content(), "html.parser")

        title = None
        author = None
        content = None

        # Title
        title_tag = (
            soup.select_one("h1")
            or soup.select_one("meta[property='og:title']")
        )

        if title_tag:
            if title_tag.name == "meta":
                title = title_tag.get("content")
            else:
                title = _safe_text(title_tag)

        # Author
        author_tag = (
            soup.select_one('[rel="author"]')
            or soup.select_one(".author-name")
            or soup.select_one("meta[name='author']")
        )

        if author_tag:
            if author_tag.name == "meta":
                author = author_tag.get("content")
            else:
                author = _safe_text(author_tag)

        # Content
        content_selectors = [
            "div.article-content",
            "div.post-content",
            "article",
            ".single-post-content",
        ]

        paragraphs = []

        for selector in content_selectors:
            container = soup.select_one(selector)

            if not container:
                continue

            for p in container.select("p"):
                text = _safe_text(p)

                if not text:
                    continue

                if len(text) < 20:
                    continue

                paragraphs.append(text)

            if paragraphs:
                break

        content = "\n\n".join(paragraphs) if paragraphs else None

        return {
            "source": "hypebae",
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
# Internal Scraper Function
# ---------------------------------------------------------

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
):
    results = []

    search_url = SEARCH_URL.format(query=quote(query))

    playwright = None
    browser = None

    try:
        playwright, browser, context = _create_browser(headless)

        page = context.new_page()

        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)

        article_links = _collect_article_links(
            page=page,
            start_date=start_date,
            end_date=end_date,
        )

        article_page = context.new_page()

        for article in article_links:
            try:
                scraped = _scrape_article(
                    page=article_page,
                    url=article["url"],
                    published_date=article["published_date"],
                )

                if scraped:
                    results.append(scraped)

            except Exception:
                continue

        return results

    except Exception:
        return []

    finally:
        try:
            if browser:
                browser.close()
        except Exception:
            pass

        try:
            if playwright:
                playwright.stop()
        except Exception:
            pass


# ---------------------------------------------------------
# Public scrape() Entrypoint
# ---------------------------------------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(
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
        start_date=datetime(2020, 1, 1),
        end_date=datetime.utcnow(),
    )

    print(f"Collected {len(data)} articles")

    for article in data:
        print(article)

from datetime import datetime
from urllib.parse import quote, urljoin

from playwright.sync_api import sync_playwright


BASE_URL = "https://www.lecturas.com"
SEARCH_URL = "https://www.lecturas.com/buscador/?q={query}"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# -------------------------------------------------------------------
# Helper Functions
# -------------------------------------------------------------------

def _create_browser(playwright, headless=True):
    browser = playwright.chromium.launch(
        headless=headless,
        slow_mo=50,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
            "--disable-infobars",
            "--start-maximized",
        ],
    )

    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1440, "height": 900},
        locale="es-ES",
        timezone_id="Europe/Madrid",
    )

    # Stealth JS
    context.add_init_script(
        """
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined
        });

        window.chrome = {
            runtime: {}
        };

        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5]
        });

        Object.defineProperty(navigator, 'languages', {
            get: () => ['es-ES', 'es', 'en']
        });
        """
    )

    page = context.new_page()

    # Extra realistic headers
    page.set_extra_http_headers(
        {
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
        }
    )

    return browser, context, page
```



def _safe_text(locator):
    try:
        if locator.count() > 0:
            text = locator.first.text_content()
            return text.strip() if text else None
    except Exception:
        pass

    return None


def _normalize_url(url):
    if not url:
        return None

    return urljoin(BASE_URL, url)


def _parse_date(date_str):
    if not date_str:
        return None

    try:
        return datetime.fromisoformat(
            date_str.replace("Z", "+00:00")
        ).isoformat()
    except Exception:
        return date_str


# -------------------------------------------------------------------
# Link Collection Logic
# -------------------------------------------------------------------


def _collect_article_links(page, query):
    collected_links = set()

    search_url = SEARCH_URL.format(query=quote(query))
    page.goto(search_url, wait_until="domcontentloaded", timeout=60000)

    try:
        page.wait_for_selector("article", timeout=15000)
    except Exception:
        return []

    # Attempt to accept cookies if present
    cookie_selectors = [
        'button:has-text("Aceptar")',
        'button:has-text("Accept")',
        '#didomi-notice-agree-button',
    ]

    for selector in cookie_selectors:
        try:
            if page.locator(selector).count() > 0:
                page.locator(selector).first.click(timeout=3000)
                page.wait_for_timeout(1000)
                break
        except Exception:
            pass

    max_load_more_clicks = 8

    for _ in range(max_load_more_clicks):
        articles = page.locator("article")

        try:
            count = articles.count()

            for idx in range(count):
                try:
                    article = articles.nth(idx)

                    link = article.locator("a.link-all").first.get_attribute(
                        "href"
                    )

                    if not link:
                        continue

                    absolute_url = _normalize_url(link)

                    if absolute_url:
                        collected_links.add(absolute_url)

                except Exception:
                    continue

        except Exception:
            pass

        # Load more articles
        try:
            load_more = page.locator("span.btn-more")

            if load_more.count() == 0:
                break

            button = load_more.first

            if not button.is_visible():
                break

            previous_count = len(collected_links)

            button.scroll_into_view_if_needed()
            page.wait_for_timeout(1000)

            button.click(timeout=5000)

            page.wait_for_timeout(3000)

            if len(collected_links) == previous_count:
                page.wait_for_timeout(2000)

        except Exception:
            break

    return list(collected_links)


# -------------------------------------------------------------------
# Article Scraping Logic
# -------------------------------------------------------------------


def _scrape_article(page, url, start_date, end_date):
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)

        title = None
        published_date = None
        author = None
        content = None

        # Title
        title_selectors = [
            "h1",
            ".article-title",
            '[itemprop="headline"]',
        ]

        for selector in title_selectors:
            title = _safe_text(page.locator(selector))
            if title:
                break

        # Published date
        time_locator = page.locator("time[itemprop='dateModified']")

        if time_locator.count() == 0:
            time_locator = page.locator("time")

        if time_locator.count() > 0:
            published_raw = (
                time_locator.first.get_attribute("datetime")
                or time_locator.first.text_content()
            )

            if published_raw:
                published_date = _parse_date(published_raw.strip())

        # Filter by date
        if published_date:
            try:
                parsed_date = datetime.fromisoformat(
                    published_date.replace("Z", "+00:00")
                )

                if parsed_date.tzinfo is not None:
                    parsed_date = parsed_date.replace(tzinfo=None)

                if parsed_date < start_date or parsed_date > end_date:
                    return None

            except Exception:
                pass

        # Author
        author_selectors = [
            ".lnk-author",
            ".author-name",
            '[rel="author"]',
        ]

        for selector in author_selectors:
            author = _safe_text(page.locator(selector))
            if author:
                break

        # Content
        content_selectors = [
            ".article-body p",
            ".content-article p",
            "article p",
        ]

        paragraphs = []

        for selector in content_selectors:
            try:
                paragraph_locator = page.locator(selector)

                if paragraph_locator.count() > 0:
                    for idx in range(paragraph_locator.count()):
                        text = _safe_text(paragraph_locator.nth(idx))

                        if text and len(text) > 30:
                            paragraphs.append(text)

                    if paragraphs:
                        break

            except Exception:
                continue

        if paragraphs:
            content = "\n".join(paragraphs)

        return {
            "source": "lecturas",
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


# -------------------------------------------------------------------
# Internal Scraper Function
# -------------------------------------------------------------------


def _run_scraper(start_date, end_date, query, headless):
    results = []

    with sync_playwright() as playwright:
        browser = None

        try:
            browser, context, page = _create_browser(
                playwright,
                headless=headless,
            )

            article_links = _collect_article_links(page, query)

            if not article_links:
                return []

            for url in article_links:
                try:
                    article_data = _scrape_article(
                        page=page,
                        url=url,
                        start_date=start_date,
                        end_date=end_date,
                    )

                    if article_data:
                        results.append(article_data)

                except Exception:
                    continue

        except Exception:
            return []

        finally:
            try:
                if browser:
                    browser.close()
            except Exception:
                pass

    return results


# -------------------------------------------------------------------
# Public Entrypoint
# -------------------------------------------------------------------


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


# -------------------------------------------------------------------
# Optional Local Testing
# -------------------------------------------------------------------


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

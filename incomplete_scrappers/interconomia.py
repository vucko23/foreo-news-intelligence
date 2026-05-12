from datetime import datetime
from urllib.parse import urljoin
import json
import re
import time

from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://www.intereconomia.com"
SOURCE_NAME = "intereconomia"


# -------------------------------------------------------------------
# Helper Functions
# -------------------------------------------------------------------

def _create_browser_context(playwright, headless=True):
    browser = playwright.chromium.launch(
        headless=headless,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
            "--disable-web-security",
            "--disable-features=IsolateOrigins,site-per-process",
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
        java_script_enabled=True,
    )

    # -----------------------------------------------------------
    # Remove Playwright fingerprints
    # -----------------------------------------------------------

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
            get: () => ['es-ES', 'es']
        });
        """
    )

    return browser, context

def _create_browser_context(playwright, headless=True):
    browser = playwright.chromium.launch(headless=headless)

    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1440, "height": 900},
        locale="es-ES",
    )

    return browser, context


def _safe_get_text(locator):
    try:
        text = locator.inner_text().strip()
        return text if text else None
    except Exception:
        return None


def _normalize_date(date_str):
    if not date_str:
        return None

    date_str = date_str.strip()

    # Format examples:
    # 11/05/2026
    # 8/05/2026
    try:
        parsed = datetime.strptime(date_str, "%d/%m/%Y")
        return parsed.isoformat()
    except Exception:
        pass

    # ISO format inside JSON-LD
    try:
        parsed = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return parsed.isoformat()
    except Exception:
        pass

    return None


def _extract_json_ld(page):
    try:
        scripts = page.locator('script[type="application/ld+json"]')
        count = scripts.count()

        for i in range(count):
            try:
                raw = scripts.nth(i).inner_text()

                if not raw:
                    continue

                data = json.loads(raw)

                if isinstance(data, dict):
                    return data

                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            return item

            except Exception:
                continue

    except Exception:
        pass

    return {}


# -------------------------------------------------------------------
# Link Collection Logic
# -------------------------------------------------------------------

def _collect_article_links(page, query):
    search_url = f"{BASE_URL}/?s={query}"

    try:
        print(f"\nOpening search URL:\n{search_url}")

        page.goto(
            search_url,
            wait_until="domcontentloaded",
            timeout=90000,
        )

        page.wait_for_timeout(8000)

    except Exception as e:
        print(f"\nFAILED TO LOAD SEARCH PAGE:\n{e}")
        return []

    # -----------------------------------------------------------
    # DEBUG HTML
    # -----------------------------------------------------------

    try:
        html = page.content()

        print("\nPAGE TITLE:")
        print(page.title())

        print("\nPAGE URL:")
        print(page.url)

        print("\nHTML LENGTH:")
        print(len(html))

        with open("intereconomia_debug.html", "w", encoding="utf-8") as f:
            f.write(html)

        print("\nSaved HTML -> intereconomia_debug.html")

    except Exception as e:
        print(f"\nFAILED TO SAVE HTML:\n{e}")

    # -----------------------------------------------------------
    # Try multiple selectors
    # -----------------------------------------------------------

    selectors = [
        'h3.elementor-post__title a',
        'article a',
        'a[href*="/programas/"]',
        'a[href*="foreo"]',
    ]

    links = set()

    for selector in selectors:
        try:
            print(f"\nTrying selector:\n{selector}")

            locators = page.locator(selector)

            count = locators.count()

            print(f"Found {count} elements")

            for i in range(min(count, 50)):
                try:
                    href = locators.nth(i).get_attribute("href")

                    if not href:
                        continue

                    href = urljoin(BASE_URL, href)

                    print(f"  -> {href}")

                    if (
                        href.startswith(BASE_URL)
                        and "/programas/" in href
                    ):
                        links.add(href)

                except Exception:
                    continue

        except Exception as e:
            print(f"Selector failed:\n{e}")

    print(f"\nFINAL UNIQUE LINKS: {len(links)}")

    return list(links)


# -------------------------------------------------------------------
# Article Scraping Logic
# -------------------------------------------------------------------

def _scrape_article(page, url, start_date, end_date):
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)

    except Exception:
        return None

    try:
        title = None
        published_date = None
        author = None
        content = None

        # -----------------------------------------------------------
        # Title
        # -----------------------------------------------------------

        title_selectors = [
            "h1",
            "h2.elementor-heading-title",
            ".elementor-heading-title",
        ]

        for selector in title_selectors:
            try:
                locator = page.locator(selector).first

                if locator.count() > 0:
                    title = _safe_get_text(locator)

                    if title:
                        break

            except Exception:
                continue

        # -----------------------------------------------------------
        # Date
        # -----------------------------------------------------------

        json_ld = _extract_json_ld(page)

        if json_ld:
            published_date = (
                json_ld.get("datePublished")
                or json_ld.get("uploadDate")
            )

        if not published_date:
            try:
                time_locator = page.locator("time").first

                if time_locator.count() > 0:
                    raw_date = _safe_get_text(time_locator)

                    published_date = _normalize_date(raw_date)

            except Exception:
                pass
        else:
            published_date = _normalize_date(published_date)

        # -----------------------------------------------------------
        # Date Filtering
        # -----------------------------------------------------------

        if published_date:
            try:
                article_date = datetime.fromisoformat(
                    published_date.replace("Z", "+00:00")
                )

                if article_date.tzinfo:
                    article_date = article_date.replace(tzinfo=None)

                if article_date < start_date or article_date > end_date:
                    return None

            except Exception:
                pass

        # -----------------------------------------------------------
        # Author
        # -----------------------------------------------------------

        author_selectors = [
            '[rel="author"]',
            ".author",
            ".elementor-post-info__item--type-author",
        ]

        for selector in author_selectors:
            try:
                locator = page.locator(selector).first

                if locator.count() > 0:
                    author = _safe_get_text(locator)

                    if author:
                        break

            except Exception:
                continue

        if not author and json_ld:
            author_data = json_ld.get("author")

            if isinstance(author_data, dict):
                author = author_data.get("name")

            elif isinstance(author_data, str):
                author = author_data

        # -----------------------------------------------------------
        # Content
        # -----------------------------------------------------------

        content_selectors = [
            ".elementor-widget-theme-post-content",
            ".entry-content",
            "article",
        ]

        paragraphs = []

        for selector in content_selectors:
            try:
                container = page.locator(selector).first

                if container.count() == 0:
                    continue

                p_tags = container.locator("p")
                p_count = p_tags.count()

                if p_count == 0:
                    continue

                for i in range(p_count):
                    try:
                        text = p_tags.nth(i).inner_text().strip()

                        if text and len(text) > 20:
                            paragraphs.append(text)

                    except Exception:
                        continue

                if paragraphs:
                    break

            except Exception:
                continue

        if paragraphs:
            content = "\n\n".join(paragraphs)

        # -----------------------------------------------------------
        # Final Article Object
        # -----------------------------------------------------------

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


# -------------------------------------------------------------------
# Internal Scraper Function
# -------------------------------------------------------------------

def _run_scraper(start_date, end_date, query, headless):
    articles = []

    with sync_playwright() as playwright:
        browser = None

        try:
            browser, context = _create_browser_context(
                playwright,
                headless=headless,
            )

            page = context.new_page()

            links = _collect_article_links(page, query)

            if not links:
                browser.close()
                return []

            for link in links:
                try:
                    article = _scrape_article(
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
            if browser:
                browser.close()

            return []

    return articles


# -------------------------------------------------------------------
# Public scrape() Entrypoint
# -------------------------------------------------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# -------------------------------------------------------------------
# Optional Local Testing
# -------------------------------------------------------------------

if __name__ == "__main__":
    import json

    start_date = datetime(2022, 1, 1)
    end_date = datetime.utcnow()

    query = "foreo"
    headless = False

    print("\n==============================")
    print("RUNNING INTERECONOMIA SCRAPER")
    print("==============================")
    print(f"Start Date : {start_date}")
    print(f"End Date   : {end_date}")
    print(f"Query      : {query}")

    with sync_playwright() as playwright:
        browser, context = _create_browser_context(
            playwright,
            headless=headless,
        )

        page = context.new_page()

        search_url = f"{BASE_URL}/?s={query}"

        print(f"\nSearch URL: {search_url}")

        try:
            print("\nOpening search page...")
            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(5000)

            print(f"\nCurrent URL:\n{page.url}")

        except Exception as e:
            print(f"\nFAILED TO LOAD SEARCH PAGE:\n{e}")
            browser.close()
            raise

        print("\nCollecting article links...\n")

        links = _collect_article_links(page, query)

        print(f"Collected {len(links)} links\n")

        for idx, link in enumerate(links, start=1):
            print(f"{idx}. {link}")

        articles = []

        print("\n==============================")
        print("SCRAPING ARTICLES")
        print("==============================\n")

        for idx, link in enumerate(links, start=1):
            print(f"[{idx}/{len(links)}] Scraping:")
            print(link)

            try:
                article = _scrape_article(
                    page=page,
                    url=link,
                    start_date=start_date,
                    end_date=end_date,
                )

                if article:
                    print("SUCCESS")
                    print(json.dumps(article, indent=2, ensure_ascii=False))
                    print()

                    articles.append(article)

                else:
                    print("SKIPPED / FAILED\n")

            except Exception as e:
                print(f"ERROR:\n{e}\n")

        browser.close()

    print("\n==============================")
    print("FINAL RESULT")
    print("==============================")
    print(f"Collected {len(articles)} articles")

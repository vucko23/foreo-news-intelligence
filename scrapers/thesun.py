# scrapers/thesun.py

from __future__ import annotations

import random
import re
from datetime import datetime
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": False,
}


BASE_URL = "https://www.thesun.co.uk"
SEARCH_URL = "https://www.thesun.co.uk/search/{query}/"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

PROFILE_DIR = "./thesun_profile"


# -------------------------------------------------------------------
# Helper functions
# -------------------------------------------------------------------


def _random_delay(page, min_ms=1200, max_ms=3200):
    page.wait_for_timeout(random.randint(min_ms, max_ms))


def _human_behavior(page):
    try:
        page.mouse.move(
            random.randint(100, 800),
            random.randint(100, 600),
            steps=random.randint(10, 25),
        )

        _random_delay(page, 300, 900)

        page.mouse.wheel(0, random.randint(400, 1200))

        _random_delay(page, 500, 1500)

    except Exception:
        pass


def _prepare_page(page):
    page.add_init_script("""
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
            get: () => ['en-GB', 'en']
        });

        Object.defineProperty(navigator, 'platform', {
            get: () => 'Win32'
        });
    """)


def _safe_goto(page, url: str) -> bool:
    try:
        page.goto(
            url,
            timeout=90000,
            wait_until="domcontentloaded",
        )

        _random_delay(page, 2500, 5000)

        _human_behavior(page)

        html = page.content().lower()

        blocked_signals = [
            "verifying you are human",
            "verify you are human",
            "checking your browser",
            "captcha",
            "access denied",
            "cf-browser-verification",
            "please enable javascript",
            "cloudflare",
        ]

        for signal in blocked_signals:
            if signal in html:
                page.wait_for_timeout(15000)
                break

        return True

    except Exception:
        return False


def _parse_date(date_str: str | None) -> datetime | None:
    if not date_str:
        return None

    date_str = date_str.strip()

    formats = [
        "%H:%M, %d %b %Y",
        "%H:%M, %d %B %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except Exception:
            continue

    return None


def _clean_text(text: str | None) -> str | None:
    if not text:
        return None

    text = re.sub(r"\s+", " ", text).strip()

    return text or None


def _is_valid_article_url(url: str) -> bool:
    if not url:
        return False

    if "/search/" in url:
        return False

    if "#" in url:
        return False

    return url.startswith("https://www.thesun.co.uk/")


# -------------------------------------------------------------------
# Link collection logic
# -------------------------------------------------------------------


def _collect_article_links(
    page,
    query: str,
) -> list[dict]:
    collected = []
    seen_urls = set()

    page_number = 1

    while True:
        search_url = f"{SEARCH_URL.format(query=query)}page/{page_number}/"

        success = _safe_goto(page, search_url)

        if not success:
            break

        _human_behavior(page)

        cards = page.locator("a.search-results__story-link").all()

        if not cards:
            break

        page_had_results = False

        for card in cards:
            try:
                href = card.get_attribute("href")

                if not href:
                    continue

                url = urljoin(BASE_URL, href)

                if url in seen_urls:
                    continue

                if not _is_valid_article_url(url):
                    continue

                title = None

                try:
                    title = _clean_text(
                        card.locator(
                            "h3.search-results__story-headline"
                        ).inner_text()
                    )
                except Exception:
                    pass

                seen_urls.add(url)

                collected.append(
                    {
                        "url": url,
                        "title": title,
                    }
                )

                page_had_results = True

            except Exception:
                continue

        if not page_had_results:
            break

        page_number += 1

        if page_number > 25:
            break

    return collected


# -------------------------------------------------------------------
# Article scraping logic
# -------------------------------------------------------------------


def _extract_updated_date(page) -> datetime | None:
    try:
        items = page.locator("div.date--updated__item").all()

        updated_date = None
        published_date = None

        for item in items:
            try:
                label = (
                    item.locator("span.updated-text")
                    .inner_text()
                    .strip()
                    .lower()
                )

                value = (
                    item.locator("span.updated-date")
                    .inner_text()
                    .strip()
                )

                parsed = _parse_date(value)

                if not parsed:
                    continue

                if "updated" in label:
                    updated_date = parsed

                elif "published" in label:
                    published_date = parsed

            except Exception:
                continue

        return updated_date or published_date

    except Exception:
        return None


def _extract_article_content(page) -> str | None:

    content_root = page.locator(
        "div.single__content.entry-content.article__content"
    )

    if content_root.count() == 0:
        content_root = page.locator("div.single__content")

    if content_root.count() == 0:
        return None

    paragraphs = []

    blacklist_patterns = [
        "sign up for the",
        "privacy policy",
        "please provide a valid email",
        "you'll now receive top stories",
        "buy here",
        "comments",
        "advertisement",
        "opens in a new tab",
        "click to share",
        "more from sun shopping",
        "newsletter",
        "thank you!",
        "promo code",
        "was £",
    ]

    nodes = content_root.locator("p").all()

    for node in nodes:
        try:
            text = _clean_text(node.inner_text())

            if not text:
                continue

            lower = text.lower()

            if any(pattern in lower for pattern in blacklist_patterns):
                continue

            # skip tiny junk paragraphs
            if len(text) < 40:
                continue

            # skip product-only lines
            if text.count("£") >= 1 and len(text) < 120:
                continue

            paragraphs.append(text)

        except Exception:
            continue

    if not paragraphs:
        return None

    return "\n\n".join(paragraphs)


def _scrape_article(page, url: str) -> dict | None:
    try:
        success = _safe_goto(page, url)

        if not success:
            return None

        _human_behavior(page)

        title = None
        author = None
        content = None
        published_date = None

        try:
            title = _clean_text(
                page.locator(
                    "h1.article-header__headline"
                ).first.inner_text()
            )
        except Exception:
            pass

        try:
            author = _clean_text(
                page.locator(
                    "div.byline__author span.display-name"
                ).first.inner_text()
            )
        except Exception:
            pass

        try:
            article_date = _extract_updated_date(page)

            if article_date:
                published_date = article_date.isoformat()
        except Exception:
            pass

        try:
            content = _extract_article_content(page)
        except Exception:
            pass

        return {
            "source": "thesun",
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
# Internal scraper function
# -------------------------------------------------------------------


def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:

    results = []

    with sync_playwright() as p:

        context = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=headless,
            user_agent=USER_AGENT,
            viewport={"width": 1400, "height": 900},
            locale="en-GB",
            timezone_id="Europe/London",
            java_script_enabled=True,
            ignore_https_errors=True,
            bypass_csp=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-web-security",
                "--no-sandbox",
                "--start-maximized",
            ],
        )

        page = context.new_page()

        _prepare_page(page)

        try:

            _safe_goto(page, BASE_URL)

            page_number = 1
            should_stop = False

            seen_urls = set()

            while not should_stop:

                search_url = (
                    f"{SEARCH_URL.format(query=query)}page/{page_number}/"
                )

                success = _safe_goto(page, search_url)

                if not success:
                    break

                cards = page.locator(
                    "a.search-results__story-link"
                ).all()

                if not cards:
                    break

                for card in cards:

                    try:
                        href = card.get_attribute("href")

                        if not href:
                            continue

                        url = urljoin(BASE_URL, href)

                        if url in seen_urls:
                            continue

                        seen_urls.add(url)

                        if not _is_valid_article_url(url):
                            continue

                        article = _scrape_article(page, url)

                        if not article:
                            continue

                        article_date = None

                        if article.get("published_date"):
                            try:
                                article_date = datetime.fromisoformat(
                                    article["published_date"]
                                )
                            except Exception:
                                pass

                        # ----------------------------------------
                        # STOP EARLY
                        # ----------------------------------------

                        if article_date:

                            if article_date < start_date:
                                should_stop = True
                                break

                            if article_date > end_date:
                                continue

                        results.append(article)

                        _random_delay(page, 1200, 3000)

                    except Exception:
                        continue

                page_number += 1

                if page_number > 25:
                    break

        except Exception:
            return []

        finally:
            context.close()

    return results


# -------------------------------------------------------------------
# Public scrape() entrypoint
# -------------------------------------------------------------------


def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs,
) -> list[dict]:

    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"],
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"],
    )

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
# Optional local testing
# -------------------------------------------------------------------


if __name__ == "__main__":

    from datetime import timedelta
    import json

    end = datetime.utcnow()
    start = end - timedelta(days=90)

    data = scrape(
        start_date=start,
        end_date=end,
        query="foreo",
        headless=False,
    )

    print(f"\nCollected {len(data)} articles\n")

    if data:
        print(json.dumps(data[0], indent=2, ensure_ascii=False))

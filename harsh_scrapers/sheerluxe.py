from __future__ import annotations

from datetime import datetime
from typing import List, Dict, Optional
from urllib.parse import urljoin

from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError,
)

BASE_URL = "https://sheerluxe.com"
SEARCH_URL = "https://sheerluxe.com/search/{query}?sort_by=date_desc"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# ---------------------------------------------------------
# HELPERS
# ---------------------------------------------------------

def _safe_text(locator) -> Optional[str]:

    try:
        if locator.count() > 0:
            text = locator.first.inner_text().strip()

            if text:
                return text

    except Exception:
        return None

    return None


def _parse_date(date_str: Optional[str]) -> Optional[datetime]:

    if not date_str:
        return None

    formats = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%d %B %Y",
    ]

    for fmt in formats:

        try:
            return datetime.strptime(date_str.strip(), fmt)

        except Exception:
            continue

    return None


def _create_context(browser):

    return browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1440, "height": 900},
        locale="en-GB",
    )


def _handle_popups(page):

    popup_selectors = [
        # Cookie buttons
        "button:has-text('Accept')",
        "button:has-text('Accept All')",
        "button:has-text('I Accept')",

        # Newsletter popups
        "button[aria-label='Close']",
        "button:has-text('Close')",
        ".fancybox-close-small",
        ".modal-close",
        ".newsletter-popup__close",

        # Generic close buttons
        "[aria-label='close']",
        "[data-dismiss='modal']",
    ]

    for selector in popup_selectors:

        try:

            locator = page.locator(selector)

            if locator.count() > 0:

                locator.first.click(timeout=2000)

                page.wait_for_timeout(1000)

        except Exception:
            continue


# ---------------------------------------------------------
# SEARCH RESULTS COLLECTION
# ---------------------------------------------------------

def _collect_article_links(
    page,
    start_date: datetime,
    end_date: datetime,
) -> List[Dict]:

    collected = []
    seen_urls = set()

    previous_count = 0
    max_scrolls = 20

    print("\nCollecting article links...\n")

    for scroll_index in range(max_scrolls):

        page.wait_for_timeout(2000)

        cards = page.locator(
            "div[data-sheerluxe-element='article-info']"
        )

        card_count = cards.count()

        print(
            f"[SCROLL {scroll_index + 1}] "
            f"Detected {card_count} cards"
        )

        # No additional cards loaded
        if card_count == previous_count:
            print("No new cards loaded. Stopping.")
            break

        previous_count = card_count

        should_stop = False

        for idx in range(card_count):

            try:

                card = cards.nth(idx)

                # -------------------------------------------------
                # DATE
                # -------------------------------------------------

                time_locator = card.locator("time").first

                if time_locator.count() == 0:
                    continue

                datetime_attr = time_locator.get_attribute(
                    "datetime"
                )

                parsed_date = _parse_date(datetime_attr)

                if not parsed_date:
                    continue

                parsed_date_naive = parsed_date.replace(
                    tzinfo=None
                )

                # Search is newest -> oldest
                if parsed_date_naive < start_date:

                    print(
                        f"Reached older article: "
                        f"{parsed_date_naive}"
                    )

                    should_stop = True
                    break

                if parsed_date_naive > end_date:
                    continue

                # -------------------------------------------------
                # ARTICLE LINK
                # -------------------------------------------------

                wrapper = card.locator(
                    "xpath=ancestor::div[contains(@class, 'tw-flex-grow')][1]"
                )

                if wrapper.count() == 0:
                    continue

                article_link = wrapper.locator(
                    "a:has(h2)"
                ).first

                if article_link.count() == 0:
                    continue

                href = article_link.get_attribute("href")

                if not href:
                    continue

                href = href.strip()

                # Ignore category pages
                if href in {
                    "/beauty",
                    "/fashion",
                    "/life",
                    "/culture",
                    "/wellness",
                    "/interiors",
                }:
                    continue

                absolute_url = urljoin(BASE_URL, href)

                if absolute_url in seen_urls:
                    continue

                seen_urls.add(absolute_url)

                print(f"FOUND ARTICLE: {absolute_url}")

                collected.append(
                    {
                        "url": absolute_url,
                        "published_date": parsed_date.isoformat(),
                    }
                )

            except Exception:
                continue

        if should_stop:
            break

        # -------------------------------------------------
        # LOAD MORE RESULTS
        # -------------------------------------------------

        page.mouse.wheel(0, 5000)

    print(f"\nCollected {len(collected)} article links\n")

    return collected


# ---------------------------------------------------------
# ARTICLE CONTENT EXTRACTION
# ---------------------------------------------------------

def _extract_article_content(page) -> Optional[str]:

    content_selectors = [
        "article",
        "main article",
        ".field--name-body",
        ".article-body",
        ".node__content",
    ]

    paragraphs = []

    for selector in content_selectors:

        try:

            container = page.locator(selector).first

            if container.count() == 0:
                continue

            p_tags = container.locator("p")

            p_count = p_tags.count()

            for idx in range(p_count):

                try:

                    text = (
                        p_tags.nth(idx)
                        .inner_text()
                        .strip()
                    )

                    if not text:
                        continue

                    if len(text) < 30:
                        continue

                    paragraphs.append(text)

                except Exception:
                    continue

            if paragraphs:
                break

        except Exception:
            continue

    if not paragraphs:
        return None

    # Deduplicate
    cleaned = []
    seen = set()

    for p in paragraphs:

        normalized = p.strip()

        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)

    return "\n\n".join(cleaned)


# ---------------------------------------------------------
# ARTICLE SCRAPING
# ---------------------------------------------------------

def _scrape_article(
    browser,
    article_data: Dict,
) -> Optional[Dict]:

    context = None
    page = None

    try:

        # -------------------------------------------------
        # FRESH INCOGNITO CONTEXT PER ARTICLE
        # -------------------------------------------------

        context = _create_context(browser)

        page = context.new_page()

        print(f"Opening: {article_data['url']}")

        page.goto(
            article_data["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(2500)

        _handle_popups(page)

        page.wait_for_timeout(1000)

        title = None
        author = None
        content = None

        published_date = article_data.get(
            "published_date"
        )

        # -------------------------------------------------
        # TITLE
        # -------------------------------------------------

        title_selectors = [
            "h1",
            ".field--name-title",
            ".article-title",
        ]

        for selector in title_selectors:

            title = _safe_text(
                page.locator(selector)
            )

            if title:
                break

        # -------------------------------------------------
        # AUTHOR
        # -------------------------------------------------

        author_selectors = [
            "[rel='author']",
            ".author",
            ".field--name-field-author",
        ]

        for selector in author_selectors:

            author = _safe_text(
                page.locator(selector)
            )

            if author:
                break

        # -------------------------------------------------
        # CONTENT
        # -------------------------------------------------

        content = _extract_article_content(page)

        # -------------------------------------------------
        # BLOCK DETECTION
        # -------------------------------------------------

        blocked_phrases = [
            "you've reached your article limit",
            "sign up to continue",
            "subscribe to continue",
            "create a free account",
        ]

        content_check = (
            (content or "") + " " + (title or "")
        ).lower()

        if any(
            phrase in content_check
            for phrase in blocked_phrases
        ):

            print("BLOCKED ARTICLE PAGE")

            return None

        print("SUCCESS")

        return {
            "source": "sheerluxe",
            "title": title,
            "url": article_data["url"],
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:

        print(f"FAILED: {e}")

        return None

    finally:

        try:
            if page:
                page.close()
        except Exception:
            pass

        try:
            if context:
                context.close()
        except Exception:
            pass


# ---------------------------------------------------------
# INTERNAL SCRAPER
# ---------------------------------------------------------

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> List[Dict]:

    results = []

    with sync_playwright() as playwright:

        browser = None

        try:

            browser = playwright.chromium.launch(
                headless=headless,
            )

            # -------------------------------------------------
            # SEARCH PAGE CONTEXT
            # -------------------------------------------------

            context = _create_context(browser)

            page = context.new_page()

            search_url = SEARCH_URL.format(
                query=query
            )

            print(f"\nOpening search page:\n{search_url}\n")

            try:

                page.goto(
                    search_url,
                    wait_until="domcontentloaded",
                    timeout=60000,
                )

            except PlaywrightTimeoutError:

                print("Search page timeout")

                context.close()

                return []

            page.wait_for_timeout(4000)

            _handle_popups(page)

            page.wait_for_timeout(2000)

            print("Search page loaded successfully\n")

            # -------------------------------------------------
            # COLLECT LINKS
            # -------------------------------------------------

            article_links = _collect_article_links(
                page=page,
                start_date=start_date,
                end_date=end_date,
            )

            page.close()
            context.close()

            # -------------------------------------------------
            # SCRAPE ARTICLES
            # -------------------------------------------------

            for idx, article in enumerate(
                article_links,
                start=1,
            ):

                print(
                    f"\n[{idx}/{len(article_links)}]"
                )

                try:

                    scraped = _scrape_article(
                        browser=browser,
                        article_data=article,
                    )

                    if scraped:
                        results.append(scraped)

                except Exception:
                    continue

        except Exception as e:

            print(f"SCRAPER FAILED: {e}")

            return []

        finally:

            if browser:
                browser.close()

    return results


# ---------------------------------------------------------
# PUBLIC ENTRYPOINT
# ---------------------------------------------------------

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> List[Dict]:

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


# ---------------------------------------------------------
# LOCAL TESTING
# ---------------------------------------------------------

if __name__ == "__main__":

    from pprint import pprint

    TEST_START_DATE = datetime(2025, 1, 1)

    TEST_END_DATE = datetime.utcnow()

    print("\n==============================")
    print("RUNNING SHEERLUXE SCRAPER")
    print("==============================")

    print(f"Start Date : {TEST_START_DATE}")
    print(f"End Date   : {TEST_END_DATE}")
    print("Query      : foreo")

    print("\nStarting scrape...\n")

    data = scrape(
        start_date=TEST_START_DATE,
        end_date=TEST_END_DATE,
        query="foreo",
        headless=False,
    )

    print("\n==============================")
    print("SCRAPE FINISHED")
    print("==============================")

    print(f"Collected {len(data)} articles\n")

    if data:

        print("URLs collected:\n")

        for idx, article in enumerate(
            data,
            start=1,
        ):
            print(
                f"{idx}. "
                f"{article.get('url')}"
            )

        print("\n==============================")
        print("FIRST ARTICLE SAMPLE")
        print("==============================\n")

        pprint(data[0])

    else:

        print("No articles collected.")

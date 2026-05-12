# scrapers/coveteur.py

from datetime import datetime, timedelta
from urllib.parse import urljoin
import json
import re

from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://coveteur.com"
BEAUTY_URL = "https://coveteur.com/beauty"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# -----------------------------------------------------------------------------
# Helper Functions
# -----------------------------------------------------------------------------

def _safe_text(element):
    try:
        return element.inner_text().strip()
    except Exception:
        return None


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _flatten_keywords(keyword_matrix) -> list[str]:
    keywords = []

    for group in keyword_matrix:
        if isinstance(group, list):
            keywords.extend(group)

    return [k.lower() for k in keywords]


def _is_foreo_related(text: str, keywords: list[str]) -> bool:
    normalized = _normalize_text(text)

    return any(keyword in normalized for keyword in keywords)


def _parse_date(date_str: str):
    if not date_str:
        return None

    formats = [
        "%B %d, %Y",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
    ]

    cleaned = date_str.replace("Published", "").strip()

    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt)
        except Exception:
            continue

    return None


# -----------------------------------------------------------------------------
# Link Collection Logic
# -----------------------------------------------------------------------------

def _collect_article_links(page, cutoff_date: datetime) -> list[str]:
    links = set()

    try:
        page.goto(
            BEAUTY_URL,
            wait_until="domcontentloaded",
            timeout=60000,
        )
        page.wait_for_timeout(3000)

        anchors = page.locator('a[href^="/"]')

        count = anchors.count()

        for i in range(count):
            try:
                anchor = anchors.nth(i)

                href = anchor.get_attribute("href")

                if not href:
                    continue

                if href.startswith("/beauty"):
                    continue

                if any(
                    x in href
                    for x in [
                        "/author/",
                        "/tag/",
                        "/category/",
                        "#",
                    ]
                ):
                    continue

                full_url = urljoin(BASE_URL, href)

                if full_url.startswith(BASE_URL):
                    links.add(full_url)

            except Exception:
                continue

    except Exception:
        return []

    return list(links)


# -----------------------------------------------------------------------------
# Article Scraping Logic
# -----------------------------------------------------------------------------

def _extract_article_json_ld(page):
    scripts = page.locator('script[type="application/ld+json"]')

    for i in range(scripts.count()):
        try:
            raw = scripts.nth(i).inner_text()

            data = json.loads(raw)

            if isinstance(data, dict) and data.get("@type") == "Article":
                return data

        except Exception:
            continue

    return None


def _extract_article_content(page) -> str | None:
    paragraphs = []

    try:
        p_tags = page.locator(".article-body p")

        count = p_tags.count()

        for i in range(count):
            text = _safe_text(p_tags.nth(i))

            if text:
                paragraphs.append(text)

    except Exception:
        return None

    return "\n\n".join(paragraphs) if paragraphs else None


def _scrape_article(page, url: str, cutoff_date: datetime, keywords: list[str]):
    try:
        page.goto(
            BEAUTY_URL,
            wait_until="domcontentloaded",
            timeout=60000,
        )
        page.wait_for_timeout(3000)

        json_ld = _extract_article_json_ld(page)

        title = None
        published_date = None
        author = None
        content = None

        if json_ld:
            title = json_ld.get("headline")

            published_date = json_ld.get("datePublished")

            authors = json_ld.get("author")

            if isinstance(authors, list) and authors:
                author = authors[0].get("name")

        content = _extract_article_content(page)

        # Fallback title
        if not title:
            h1 = page.locator("h1").first
            title = _safe_text(h1)

        # Parse published date
        parsed_date = _parse_date(published_date)

        if not parsed_date:
            date_el = page.locator("p:has-text('Published')").first
            raw_date = _safe_text(date_el)

            parsed_date = _parse_date(raw_date)

        # Skip if older than cutoff
        if parsed_date and parsed_date < cutoff_date:
            return None

        combined_text = f"{title or ''}\n{content or ''}"

        # Filter only FOREO-related articles
        if not _is_foreo_related(combined_text, keywords):
            return None

        return {
            "source": "coveteur",
            "title": title,
            "url": url,
            "published_date": (
                parsed_date.isoformat() if parsed_date else None
            ),
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


# -----------------------------------------------------------------------------
# Internal Scraper
# -----------------------------------------------------------------------------

def _run_scraper(start_date: datetime, end_date: datetime, query: str, headless: bool):
    articles = []

    cutoff_date = max(
        start_date,
        datetime.utcnow() - timedelta(days=30)
    )

    # Import orchestrator keyword matrix
    try:
        from orchestrator import KEYWORD_MATRIX

        keywords = _flatten_keywords(KEYWORD_MATRIX)

    except Exception:
        keywords = [
            "foreo",
            "foreo's",
            "foreos",
            "foreo bear",
            "bear 2",
            "foreo luna",
        ]

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless
        )

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 900},
        )

        page = context.new_page()

        try:
            article_links = _collect_article_links(
                page,
                cutoff_date=cutoff_date
            )

            for url in article_links:
                article = _scrape_article(
                    page=page,
                    url=url,
                    cutoff_date=cutoff_date,
                    keywords=keywords,
                )

                if article:
                    articles.append(article)

        except Exception:
            return []

        finally:
            browser.close()

    return articles


# -----------------------------------------------------------------------------
# Public Entrypoint
# -----------------------------------------------------------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"]
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"]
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


# -----------------------------------------------------------------------------
# Local Testing
# -----------------------------------------------------------------------------

if __name__ == "__main__":
    from pprint import pprint

    start = datetime.utcnow() - timedelta(days=30)
    end = datetime.utcnow()

    print("\n==============================")
    print("RUNNING COVETEUR SCRAPER")
    print("==============================")
    print(f"Start Date : {start}")
    print(f"End Date   : {end}")
    print()

    # Load keywords
    try:
        from orchestrator import KEYWORD_MATRIX

        keywords = _flatten_keywords(KEYWORD_MATRIX)

    except Exception:
        keywords = [
            "foreo",
            "foreo's",
            "foreos",
            "foreo bear",
            "bear 2",
            "foreo luna",
        ]

    print("Loaded Keywords:")
    pprint(keywords)
    print()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            slow_mo=500,
        )

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 900},
        )

        page = context.new_page()

        print(f"\nOpening listing page:\n{BEAUTY_URL}\n")

        page.goto(
            BEAUTY_URL,
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(5000)

        print("Current URL:", page.url)
        print("Page title :", page.title())

        html = page.content()

        print("\nHTML LENGTH:", len(html))

        print("\nFOREO EXISTS?:", "foreo" in html.lower())

        print("\nFIRST 1000 CHARS:\n")
        print(html[:1000])

        print("Page loaded.")
        print(f"Page title: {page.title()}")
        print()

        anchors = page.locator('a[href^="/"]')

        count = anchors.count()

        print(f"Found {count} anchor elements\n")

        collected_links = set()

        cards = page.locator("a")

        count = cards.count()

        print(f"\nTotal links found: {count}\n")

        for i in range(min(count, 50)):
            try:
                card = cards.nth(i)

                text = card.inner_text().strip()
                href = card.get_attribute("href")

                if text:
                    print("=" * 80)
                    print("TEXT:")
                    print(text[:300])
                    print("\nHREF:")
                    print(href)

            except Exception:
                pass

        for i in range(min(count, 100)):
            try:
                anchor = anchors.nth(i)

                href = anchor.get_attribute("href")

                if not href:
                    continue

                if href.startswith("/beauty"):
                    continue

                full_url = urljoin(BASE_URL, href)

                if full_url.startswith(BASE_URL):
                    collected_links.add(full_url)

            except Exception as e:
                print(f"Anchor parse error: {e}")

        print("\n==============================")
        print("COLLECTED URLS")
        print("==============================")

        for idx, url in enumerate(sorted(collected_links)):
            print(f"[{idx+1}] {url}")

        print(f"\nTotal candidate URLs: {len(collected_links)}\n")

        articles = []

        cutoff_date = datetime.utcnow() - timedelta(days=30)

        print("\n==============================")
        print("SCRAPING ARTICLES")
        print("==============================\n")

        for idx, url in enumerate(sorted(collected_links)):
            try:
                print(f"\n[{idx+1}] Opening: {url}")

                article = _scrape_article(
                    page=page,
                    url=url,
                    cutoff_date=cutoff_date,
                    keywords=keywords,
                )

                if article:
                    print("✅ MATCHED FOREO ARTICLE")
                    print(f"Title : {article['title']}")
                    print(f"Date  : {article['published_date']}")
                    print(f"Author: {article['author']}")
                    print()

                    articles.append(article)

                else:
                    print("❌ Skipped")

            except Exception as e:
                print(f"ERROR: {e}")

        browser.close()

    print("\n==============================")
    print("FINAL RESULTS")
    print("==============================")
    print(f"Collected {len(articles)} articles\n")

    for article in articles:
        pprint(article)
        print()

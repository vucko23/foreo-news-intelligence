# scrapers/larazon.py

from datetime import datetime
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://www.larazon.es"
SEARCH_URL = "https://www.larazon.es/buscador/"


def normalize_url(url: str) -> str:
    if not url:
        return ""

    return urljoin(BASE_URL, url)


def parse_date(date_str: str) -> datetime | None:
    """
    Parses:
    30-04-2026 | 00:30 H
    """

    if not date_str:
        return None

    try:
        cleaned = (
            date_str.replace("H", "")
            .replace("|", "")
            .strip()
        )

        return datetime.strptime(cleaned, "%d-%m-%Y %H:%M")

    except Exception:
        return None


def safe_inner_text(page, selectors: list[str]) -> str | None:
    """
    Try multiple selectors safely.
    """

    for selector in selectors:
        try:
            el = page.query_selector(selector)

            if el:
                text = el.inner_text().strip()

                if text:
                    return text

        except Exception:
            continue

    return None


def extract_article_content(page) -> str | None:
    """
    Extract full article content.
    """

    selectors = [
        # Modern LaRazon layouts
        "article p",
        ".article-body p",
        ".voc-body p",
        ".article__content p",
        ".news-body p",
        ".content-body p",

        # Additional fallbacks
        "main p",
    ]

    paragraphs = []

    for selector in selectors:
        try:
            elements = page.query_selector_all(selector)

            temp_paragraphs = []

            for el in elements:
                try:
                    text = el.inner_text().strip()

                    if not text:
                        continue

                    # Skip junk
                    lowered = text.lower()

                    if lowered in [
                        "comentarios",
                        "seguir leyendo",
                        "publicidad",
                    ]:
                        continue

                    if len(text) < 40:
                        continue

                    temp_paragraphs.append(text)

                except Exception:
                    continue

            # Good content found
            if len(temp_paragraphs) >= 3:
                paragraphs = temp_paragraphs
                break

        except Exception:
            continue

    if not paragraphs:
        return None

    # Remove duplicates while preserving order
    seen = set()
    cleaned = []

    for p in paragraphs:
        if p not in seen:
            seen.add(p)
            cleaned.append(p)

    return "\n\n".join(cleaned)


def collect_article_links(page, query: str) -> list[dict]:
    """
    Collect article URLs from search.
    """

    collected = []

    try:
        page.goto(
            SEARCH_URL,
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(3000)

        search_input = page.locator("#search-input")

        if search_input.count() == 0:
            return []

        search_input.fill(query)

        page.keyboard.press("Enter")

        page.wait_for_timeout(5000)

        try:
            page.wait_for_selector("li.news-search", timeout=15000)
        except Exception:
            return []

        results = page.query_selector_all("li.news-search")

        for item in results:
            try:
                title_el = item.query_selector("a.article__title")

                if not title_el:
                    continue

                url = title_el.get_attribute("href")

                if not url:
                    continue

                title = title_el.inner_text().strip()

                author = None
                published_date = None

                author_el = item.query_selector(".article__author span")

                if author_el:
                    author = author_el.inner_text().strip()

                time_el = item.query_selector(".article__author time")

                if time_el:
                    published_date = time_el.inner_text().strip()

                collected.append({
                    "url": normalize_url(url),
                    "title": title,
                    "author": author,
                    "published_date": published_date,
                })

            except Exception:
                continue

    except Exception:
        return []

    return collected


def scrape_article(
    page,
    article_data: dict,
    start_date: datetime,
    end_date: datetime,
) -> dict | None:
    """
    Scrape individual article.
    """

    try:
        url = article_data.get("url")

        if not url:
            return None

        page.goto(
            url,
            wait_until="networkidle",
            timeout=60000,
        )

        page.wait_for_timeout(3000)

        # Sometimes article text lazy-loads
        try:
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(1500)
        except Exception:
            pass

        title = article_data.get("title")
        author = article_data.get("author")

        raw_date = article_data.get("published_date")

        published_dt = parse_date(raw_date) if raw_date else None

        # Date filtering
        if published_dt:
            if published_dt < start_date:
                return None

            if published_dt > end_date:
                return None

        # Fallback title extraction
        if not title:
            title = safe_inner_text(page, [
                "h1",
                ".article-title",
                ".voc-title",
            ])

        # Fallback author extraction
        if not author:
            author = safe_inner_text(page, [
                "[rel='author']",
                ".article-author",
                ".voc-author-name",
            ])

        # FULL ARTICLE CONTENT
        content = extract_article_content(page)

        # Additional fallback using JS
        if not content:
            try:
                content = page.evaluate("""
                () => {
                    const paragraphs = Array.from(document.querySelectorAll('p'));

                    return paragraphs
                        .map(p => p.innerText.trim())
                        .filter(t => t.length > 60)
                        .join('\\n\\n');
                }
                """)

                if content:
                    content = content.strip()

            except Exception:
                content = None

        # Final cleanup
        if content and len(content) < 100:
            content = None

        published_iso = (
            published_dt.isoformat()
            if published_dt
            else None
        )

        return {
            "source": "larazon",
            "title": title,
            "url": url,
            "published_date": published_iso,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:
    """
    Internal scraper runner.
    """

    results = []

    try:
        with sync_playwright() as p:

            browser = p.chromium.launch(
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                ],
            )

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={
                    "width": 1366,
                    "height": 768,
                },
                locale="es-ES",
            )

            search_page = context.new_page()

            article_links = collect_article_links(
                page=search_page,
                query=query,
            )

            if not article_links:
                browser.close()
                return []

            for article_data in article_links:
                try:
                    article_page = context.new_page()

                    article = scrape_article(
                        page=article_page,
                        article_data=article_data,
                        start_date=start_date,
                        end_date=end_date,
                    )

                    article_page.close()

                    if article:
                        results.append(article)

                except Exception:
                    continue

            browser.close()

    except Exception:
        return []

    return results


def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs,
) -> list[dict]:
    """
    Public orchestrator entrypoint.
    """

    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"],
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"],
    )

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


if __name__ == "__main__":

    from pprint import pprint

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    for article in data[:3]:
        pprint(article)
        print("\n" + "=" * 80 + "\n")

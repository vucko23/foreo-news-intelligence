from datetime import datetime
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.gq.com"
SOURCE_NAME = "gq"

DEFAULT_CONFIG = {
    "query": "FOREO",
    "headless": True,
}


# =========================================================
# Helper Functions
# =========================================================

def _create_article_payload(
    title=None,
    url="",
    published_date=None,
    author=None,
    content=None,
):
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


def _parse_date(date_text):
    if not date_text:
        return None

    formats = [
        "%B %d, %Y",
        "%b %d, %Y",
        "%Y-%m-%d",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(
                date_text.strip(),
                fmt,
            ).isoformat()
        except Exception:
            continue

    return None


def _is_date_in_range(
    date_str,
    start_date,
    end_date,
):
    if not date_str:
        return True

    try:
        article_date = datetime.fromisoformat(
            date_str
        )

        return (
            start_date
            <= article_date
            <= end_date
        )

    except Exception:
        return True


def _clean_text(text):
    if not text:
        return None

    return " ".join(
        text.split()
    ).strip()


def _extract_content(container):
    paragraphs = []

    for el in container.select(
        "p, h2, h3, li"
    ):
        text = _clean_text(
            el.get_text(" ", strip=True)
        )

        if (
            text
            and len(text) > 30
            and text not in paragraphs
        ):
            paragraphs.append(text)

    if not paragraphs:
        return None

    return "\n\n".join(paragraphs)


# =========================================================
# Link Collection Logic
# =========================================================

def _collect_article_links(
    page,
    query,
    start_date,
    end_date,
):
    search_url = (
        f"{BASE_URL}/search?"
        f"q={quote(query)}&sort=score+desc"
    )

    try:
        page.goto(
            search_url,
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(5000)

    except Exception:
        return []

    # Small controlled scrolling
    for _ in range(3):
        page.mouse.wheel(0, 3000)
        page.wait_for_timeout(1500)

    soup = BeautifulSoup(
        page.content(),
        "html.parser",
    )

    cards = soup.select(
        "div.summary-item"
    )

    results = []
    seen = set()

    for card in cards:
        try:
            link_el = card.select_one(
                "a.summary-item__hed-link"
            )

            if not link_el:
                continue

            href = link_el.get("href")

            if not href:
                continue

            article_url = urljoin(
                BASE_URL,
                href,
            )

            if article_url in seen:
                continue

            seen.add(article_url)

            title_el = card.select_one(
                "h2.summary-item__hed"
            )

            title = (
                _clean_text(
                    title_el.get_text(
                        strip=True
                    )
                )
                if title_el
                else None
            )

            time_el = card.select_one(
                "time"
            )

            published_date = _parse_date(
                time_el.get_text(
                    strip=True
                )
                if time_el
                else None
            )

            if not _is_date_in_range(
                published_date,
                start_date,
                end_date,
            ):
                continue

            results.append(
                {
                    "title": title,
                    "url": article_url,
                    "published_date": published_date,
                }
            )

        except Exception:
            continue

    return results


# =========================================================
# Article Scraping Logic
# =========================================================

def _scrape_article(
    context,
    article_meta,
):
    page = None

    try:
        page = context.new_page()

        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(4000)

        soup = BeautifulSoup(
            page.content(),
            "html.parser",
        )

        # -----------------------------
        # Title
        # -----------------------------
        title = article_meta.get(
            "title"
        )

        if not title:
            title_el = soup.find("h1")

            title = (
                _clean_text(
                    title_el.get_text(
                        strip=True
                    )
                )
                if title_el
                else None
            )

        # -----------------------------
        # Author
        # -----------------------------
        author = None

        author_selectors = [
            '[data-testid="BylineName"]',
            ".byline__name",
            'meta[name="author"]',
        ]

        for selector in author_selectors:
            el = soup.select_one(selector)

            if not el:
                continue

            if el.name == "meta":
                author = _clean_text(
                    el.get("content")
                )
            else:
                author = _clean_text(
                    el.get_text(
                        " ",
                        strip=True,
                    )
                )

            if author:
                break

        # -----------------------------
        # Published Date
        # -----------------------------
        published_date = article_meta.get(
            "published_date"
        )

        if not published_date:
            time_el = soup.find("time")

            if time_el:
                datetime_attr = (
                    time_el.get("datetime")
                )

                if datetime_attr:
                    published_date = (
                        datetime_attr
                    )
                else:
                    published_date = (
                        _parse_date(
                            time_el.get_text(
                                strip=True
                            )
                        )
                    )

        # -----------------------------
        # Content
        # -----------------------------
        content = None

        content_selectors = [
            "article",
            "main",
            '[class*="body"]',
            '[class*="content"]',
            '[class*="Article"]',
        ]

        for selector in content_selectors:
            containers = soup.select(
                selector
            )

            if not containers:
                continue

            for container in containers:
                extracted = _extract_content(
                    container
                )

                if (
                    extracted
                    and len(extracted) > 200
                ):
                    content = extracted
                    break

            if content:
                break

        return _create_article_payload(
            title=title,
            url=article_meta["url"],
            published_date=published_date,
            author=author,
            content=content,
        )

    except Exception:
        return None

    finally:
        if page:
            page.close()


# =========================================================
# Internal Scraper Function
# =========================================================

def _run_scraper(
    start_date,
    end_date,
    query,
    headless,
):
    articles = []

    user_agent = (
        "Mozilla/5.0 "
        "(Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 "
        "(KHTML, like Gecko) "
        "Chrome/123.0.0.0 "
        "Safari/537.36"
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless
        )

        context = browser.new_context(
            user_agent=user_agent,
            viewport={
                "width": 1440,
                "height": 900,
            },
        )

        page = context.new_page()

        try:
            article_links = (
                _collect_article_links(
                    page=page,
                    query=query,
                    start_date=start_date,
                    end_date=end_date,
                )
            )

            for article_meta in article_links:
                try:
                    article = _scrape_article(
                        context=context,
                        article_meta=article_meta,
                    )

                    if article:
                        articles.append(
                            article
                        )

                except Exception:
                    continue

        except Exception:
            return []

        finally:
            browser.close()

    return articles


# =========================================================
# Public Entrypoint
# =========================================================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> list[dict]:

    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"],
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"],
    )

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# =========================================================
# Local Testing
# =========================================================

if __name__ == "__main__":
    import json

    data = scrape(
        start_date=datetime(2020, 1, 1),
        end_date=datetime.utcnow(),
        query="FOREO",
        headless=False,
    )

    print(
        f"Collected {len(data)} articles"
    )

    print(
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
        )
    )

from datetime import datetime
from urllib.parse import quote, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": False,
}


BASE_URL = "https://www.mirror.co.uk"
SEARCH_URL = "https://www.mirror.co.uk/search/?q={query}"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# =========================================================
# Helper Functions
# =========================================================

def _clean_url(url: str) -> str:
    """
    Remove tracking query params and fragments.
    """

    try:

        parsed = urlparse(url)

        cleaned = parsed._replace(
            query="",
            fragment=""
        )

        return urlunparse(cleaned)

    except Exception:
        return url


def _parse_date(date_str: str) -> datetime | None:
    """
    Parse dates like:
    30/04/2026
    """

    if not date_str:
        return None

    try:

        return datetime.strptime(
            date_str.strip(),
            "%d/%m/%Y"
        )

    except Exception:
        return None


def _normalize_whitespace(
    text: str | None
) -> str | None:

    if not text:
        return None

    cleaned = " ".join(text.split())

    return cleaned if cleaned else None


def _safe_text(element) -> str | None:

    if not element:
        return None

    return _normalize_whitespace(
        element.get_text(
            " ",
            strip=True
        )
    )


def _build_article_payload(
    title: str | None,
    url: str,
    published_date: str | None,
    author: str | None,
    content: str | None,
) -> dict:

    return {
        "source": "mirror",
        "title": title,
        "url": url,
        "published_date": published_date,
        "author": author,
        "content": content,
        "summary": None,
        "keywords": [],
        "scraped_at": datetime.utcnow().isoformat()
    }


# =========================================================
# Cloudflare / Bot Bypass
# =========================================================

def _solve_cloudflare(page) -> bool:
    """
    Wait for Cloudflare / anti-bot page
    to clear automatically.
    """

    print("\nChecking for Cloudflare block...")

    max_wait = 90

    for second in range(max_wait):

        title = page.title()

        print(
            f"[{second + 1}/{max_wait}] "
            f"{title}"
        )

        # SUCCESS CONDITIONS

        if (
            "mirror" in title.lower()
            and "error" not in title.lower()
        ):

            print(
                "\nCloudflare cleared"
            )

            return True

        # MANUAL CAPTCHA
        # User can solve if browser visible

        if (
            "attention required" in title.lower()
            or "just a moment" in title.lower()
        ):

            print(
                "\nWaiting for manual/cloudflare solve..."
            )

        page.wait_for_timeout(1000)

    print(
        "\nCloudflare not cleared"
    )

    return False


# =========================================================
# Search Page Parsing
# =========================================================

def _collect_article_links(
    page,
    start_date: datetime,
    end_date: datetime,
) -> list[dict]:

    print(
        "\nWaiting for page stabilization..."
    )

    page.wait_for_timeout(5000)

    html = page.content()

    with open(
        "mirror_live_debug.html",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(html)

    print(
        "\nSaved mirror_live_debug.html"
    )

    cards = page.locator(
        "div.search--card"
    )

    card_count = cards.count()

    print(
        f"\nFound {card_count} cards"
    )

    if card_count == 0:

        print(
            "\nNo cards detected."
        )

        return []

    collected = []
    seen_urls = set()

    for idx in range(card_count):

        try:

            card = cards.nth(idx)

            # LINK

            link_locator = card.locator(
                "div.search--content a"
            ).first

            raw_url = (
                link_locator
                .get_attribute("href")
            )

            if not raw_url:
                continue

            article_url = _clean_url(
                urljoin(
                    BASE_URL,
                    raw_url
                )
            )

            if article_url in seen_urls:
                continue

            seen_urls.add(article_url)

            # TITLE

            title = None

            title_locator = card.locator(
                "div.search--content h6"
            ).first

            if title_locator.count() > 0:

                title = (
                    _normalize_whitespace(
                        title_locator.inner_text()
                    )
                )

            # DATE

            date_text = None

            date_locator = card.locator(
                "div.publication--details span"
            ).first

            if date_locator.count() > 0:

                date_text = (
                    _normalize_whitespace(
                        date_locator.inner_text()
                    )
                )

            published_date = None

            if (
                date_text
                and "•" in date_text
            ):

                published_date = (
                    date_text
                    .split("•")[-1]
                    .strip()
                )

            else:

                published_date = date_text

            parsed_date = _parse_date(
                published_date
            )

            print("\n-------------------")
            print(f"Card #{idx + 1}")
            print(f"Title : {title}")
            print(f"Date  : {published_date}")
            print(f"URL   : {article_url}")

            if not parsed_date:
                continue

            if parsed_date > end_date:
                continue

            if parsed_date < start_date:
                continue

            collected.append(
                {
                    "title": title,
                    "url": article_url,
                    "published_date": (
                        parsed_date.isoformat()
                    ),
                }
            )

        except Exception as e:

            print(
                f"Card parsing failed: {e}"
            )

            continue

    return collected


# =========================================================
# Article Scraping
# =========================================================

def _extract_article_content(
    soup: BeautifulSoup
) -> str | None:

    possible_selectors = [
        "article",
        "div.article-body",
        'div[data-test-id="article-body"]',
        ".live-event-lead-entry",
    ]

    container = None

    for selector in possible_selectors:

        container = soup.select_one(
            selector
        )

        if container:
            break

    if not container:
        return None

    paragraphs = container.select("p")

    content_parts = []

    for paragraph in paragraphs:

        text = _safe_text(paragraph)

        if not text:
            continue

        lowered = text.lower()

        if any(
            junk in lowered
            for junk in [
                "advertisement",
                "click here",
                "read more",
                "sign up",
                "follow us",
                "whatsapp",
            ]
        ):
            continue

        if len(text) < 30:
            continue

        content_parts.append(text)

    if not content_parts:
        return None

    return "\n\n".join(content_parts)


def _scrape_article(
    page,
    article_meta: dict
) -> dict | None:

    try:

        print(
            f"\nScraping article:"
        )

        print(
            article_meta["url"]
        )

        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=90000,
        )

        page.wait_for_timeout(3000)

        soup = BeautifulSoup(
            page.content(),
            "html.parser"
        )

        # TITLE

        title = None

        title_selectors = [
            "h1",
            'meta[property="og:title"]',
        ]

        for selector in title_selectors:

            element = soup.select_one(
                selector
            )

            if not element:
                continue

            if element.name == "meta":

                title = element.get(
                    "content"
                )

            else:

                title = _safe_text(
                    element
                )

            if title:
                break

        # AUTHOR

        author = None

        author_selectors = [
            'meta[name="author"]',
            '[rel="author"]',
            ".author",
            ".article-author",
        ]

        for selector in author_selectors:

            element = soup.select_one(
                selector
            )

            if not element:
                continue

            if element.name == "meta":

                author = element.get(
                    "content"
                )

            else:

                author = _safe_text(
                    element
                )

            if author:
                break

        # CONTENT

        content = _extract_article_content(
            soup
        )

        return _build_article_payload(
            title=title,
            url=article_meta["url"],
            published_date=article_meta[
                "published_date"
            ],
            author=author,
            content=content,
        )

    except Exception as e:

        print(
            f"Article scraping failed: {e}"
        )

        return None


# =========================================================
# Internal Scraper
# =========================================================

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:

    articles = []

    search_url = SEARCH_URL.format(
        query=quote(query)
    )

    print(
        f"\nSearch URL: {search_url}"
    )

    with sync_playwright() as p:

        context = (
            p.chromium
            .launch_persistent_context(
                user_data_dir=(
                    "mirror_playwright_profile"
                ),

                headless=headless,

                channel="chrome",

                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--start-maximized",
                ],

                viewport={
                    "width": 1440,
                    "height": 900,
                },

                user_agent=USER_AGENT,
            )
        )

        try:

            page = context.new_page()

            print(
                "\nOpening search page..."
            )

            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=90000,
            )

            # SAVE INITIAL HTML

            with open(
                "mirror_initial_response.html",
                "w",
                encoding="utf-8"
            ) as f:

                f.write(page.content())

            print(
                "\nSaved mirror_initial_response.html"
            )

            # SOLVE CLOUDFLARE

            success = _solve_cloudflare(
                page
            )

            if not success:

                print(
                    "\nCould not bypass Cloudflare"
                )

                return []

            # SAVE POST-BYPASS HTML

            with open(
                "mirror_post_bypass.html",
                "w",
                encoding="utf-8"
            ) as f:

                f.write(page.content())

            print(
                "\nSaved mirror_post_bypass.html"
            )

            article_links = (
                _collect_article_links(
                    page=page,
                    start_date=start_date,
                    end_date=end_date,
                )
            )

            print(
                f"\nCollected "
                f"{len(article_links)} "
                f"filtered links"
            )

            if not article_links:
                return []

            article_page = (
                context.new_page()
            )

            for idx, article_meta in enumerate(
                article_links
            ):

                print(
                    "\n============================"
                )

                print(
                    f"ARTICLE "
                    f"{idx + 1} / "
                    f"{len(article_links)}"
                )

                print(
                    "============================"
                )

                try:

                    article = _scrape_article(
                        page=article_page,
                        article_meta=article_meta,
                    )

                    if article:
                        articles.append(
                            article
                        )

                except Exception as e:

                    print(
                        f"Failed article: {e}"
                    )

                    continue

            return articles

        except Exception as e:

            print(
                f"\nSCRAPER ERROR: {e}"
            )

            return []

        finally:

            context.close()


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

    except Exception as e:

        print(
            f"Public scrape() failed: {e}"
        )

        return []


# =========================================================
# Local Testing
# =========================================================

if __name__ == "__main__":

    import json

    START_DATE = datetime(
        2025,
        1,
        1
    )

    END_DATE = datetime.utcnow()

    QUERY = "foreo"

    print("\n==============================")
    print("RUNNING MIRROR SCRAPER")
    print("==============================")
    print(f"Start Date : {START_DATE}")
    print(f"End Date   : {END_DATE}")
    print(f"Query      : {QUERY}")

    data = scrape(
        start_date=START_DATE,
        end_date=END_DATE,
        query=QUERY,
        headless=False,
    )

    print("\n==============================")
    print(
        f"Collected {len(data)} articles"
    )
    print("==============================")

    print(
        json.dumps(
            data[:3],
            indent=2,
            ensure_ascii=False
        )
    )

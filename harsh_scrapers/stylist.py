# scrapers/stylist.py

from datetime import datetime
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://www.stylist.co.uk"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# =========================================================
# Helper Functions
# =========================================================

def _build_search_url(query: str) -> str:
    return f"{BASE_URL}/search?q={quote(query)}"


def _create_browser(playwright, headless: bool = True):
    return playwright.chromium.launch(headless=headless)


def _clean_text(value):
    if not value:
        return None

    text = " ".join(value.strip().split())
    return text or None


def _safe_get_text(element):
    if not element:
        return None
    return _clean_text(element.get_text(" ", strip=True))


def _safe_attr(element, attr):
    if not element:
        return None
    return element.get(attr)


def _debug(message: str):
    """
    Lightweight debug logger.
    Kept intentionally minimal.
    """
    print(f"[stylist] {message}")


# =========================================================
# Link Collection Logic
# =========================================================

def _collect_article_links(page, search_url: str):
    """
    Collect article cards from the search page.

    Returns:
        list[dict]
    """

    results = []

    try:
        _debug(f"Opening search page: {search_url}")

        page.goto(search_url, wait_until="domcontentloaded", timeout=60000)

        # Wait a little for Next.js hydration
        page.wait_for_timeout(3000)

        html = page.content()
        soup = BeautifulSoup(html, "html.parser")

        # -------------------------------------------------
        # DEBUG SIGNALS
        # -------------------------------------------------

        page_title = _clean_text(soup.title.get_text()) if soup.title else None
        _debug(f"Page title: {page_title}")

        if "Nothing here yet" in html:
            _debug("Search page returned EMPTY STATE.")

        # -------------------------------------------------
        # Find article cards
        # -------------------------------------------------

        article_cards = soup.select("article.article-card")

        _debug(f"Detected article cards: {len(article_cards)}")

        for card in article_cards:

            try:
                link_el = card.select_one("h3.article-card__title a")

                if not link_el:
                    continue

                href = _safe_attr(link_el, "href")

                if not href:
                    continue

                url = urljoin(BASE_URL, href)

                title = _safe_get_text(link_el)

                author_el = card.select_one(".author a")
                author = _safe_get_text(author_el)

                time_el = card.select_one("time")

                published_date = (
                    _safe_attr(time_el, "datetime")
                    if time_el
                    else None
                )

                results.append({
                    "url": url,
                    "title": title,
                    "author": author,
                    "published_date": published_date,
                })

            except Exception:
                continue

        # -------------------------------------------------
        # DEBUG PREVIEW
        # -------------------------------------------------

        if results:
            _debug("Preview of collected search results:")

            for idx, item in enumerate(results[:5], start=1):
                _debug(
                    f"{idx}. {item['title']} | "
                    f"{item['published_date']} | "
                    f"{item['url']}"
                )
        else:
            _debug("No article links collected.")

        return results

    except Exception as e:
        _debug(f"Search page failed: {e}")
        return []


# =========================================================
# Article Scraping Logic
# =========================================================

def _scrape_article(page, metadata: dict):
    """
    Scrape individual article page.
    """

    url = metadata["url"]

    try:
        _debug(f"Scraping article: {url}")

        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)

        soup = BeautifulSoup(page.content(), "html.parser")

        # -------------------------------------------------
        # Title
        # -------------------------------------------------

        title = metadata.get("title")

        if not title:
            title_el = soup.find("h1")
            title = _safe_get_text(title_el)

        # -------------------------------------------------
        # Author
        # -------------------------------------------------

        author = metadata.get("author")

        if not author:
            author_selectors = [
                '[rel="author"]',
                '.author',
                '.article-author',
            ]

            for selector in author_selectors:
                el = soup.select_one(selector)
                if el:
                    author = _safe_get_text(el)
                    if author:
                        break

        # -------------------------------------------------
        # Published Date
        # -------------------------------------------------

        published_date = metadata.get("published_date")

        if not published_date:
            time_el = soup.find("time")

            if time_el:
                published_date = (
                    time_el.get("datetime")
                    or _safe_get_text(time_el)
                )

        # -------------------------------------------------
        # Content
        # -------------------------------------------------

        content = None

        article_selectors = [
            "article",
            '[data-testid="article-body"]',
            ".article-body",
            ".content-body",
            "main",
        ]

        article_container = None

        for selector in article_selectors:
            article_container = soup.select_one(selector)

            if article_container:
                break

        if article_container:
            paragraphs = article_container.find_all("p")

            cleaned_paragraphs = []

            for p in paragraphs:
                text = _safe_get_text(p)

                if not text:
                    continue

                # Remove very short junk fragments
                if len(text) < 30:
                    continue

                cleaned_paragraphs.append(text)

            if cleaned_paragraphs:
                content = "\n\n".join(cleaned_paragraphs)

        # -------------------------------------------------
        # Final Schema
        # -------------------------------------------------

        return {
            "source": "stylist",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        _debug(f"Failed article scrape: {url} | {e}")
        return None


# =========================================================
# Internal Scraper
# =========================================================

def _run_scraper(start_date, end_date, query="foreo", headless=True):

    collected_articles = []

    search_url = _build_search_url(query)

    with sync_playwright() as p:

        browser = None

        try:
            browser = _create_browser(
                playwright=p,
                headless=headless,
            )

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1440, "height": 900},
            )

            page = context.new_page()

            # -------------------------------------------------
            # Collect links
            # -------------------------------------------------

            article_links = _collect_article_links(
                page=page,
                search_url=search_url,
            )

            _debug(f"Total candidate articles: {len(article_links)}")

            # -------------------------------------------------
            # Scrape each article
            # -------------------------------------------------

            for item in article_links:

                try:
                    article = _scrape_article(page, item)

                    if not article:
                        continue

                    # -----------------------------------------
                    # Date filtering
                    # -----------------------------------------

                    published_date = article.get("published_date")

                    if published_date:
                        try:
                            parsed_date = datetime.fromisoformat(
                                published_date.replace("Z", "+00:00")
                            )

                            if parsed_date.replace(tzinfo=None) < start_date:
                                continue

                            if parsed_date.replace(tzinfo=None) > end_date:
                                continue

                        except Exception:
                            pass

                    collected_articles.append(article)

                except Exception:
                    continue

            return collected_articles

        except Exception as e:
            _debug(f"Scraper failed: {e}")
            return []

        finally:
            if browser:
                browser.close()


# =========================================================
# Public Entrypoint
# =========================================================

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:

    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# =========================================================
# Local Test
# =========================================================

if __name__ == "__main__":

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=True,  # useful for local verification
    )

    print("\n")
    print("=" * 50)
    print(f"Collected {len(data)} articles")
    print("=" * 50)

    if not data:
        print("No articles found.")

    else:
        for idx, article in enumerate(data[:5], start=1):
            print(f"\n[{idx}]")
            print(f"Title: {article['title']}")
            print(f"URL: {article['url']}")
            print(f"Published: {article['published_date']}")
            print(f"Author: {article['author']}")
            print(f"Content Length: {len(article['content'] or '')}")

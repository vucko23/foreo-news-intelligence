# scrapers/womanandhome.py

from datetime import datetime
from urllib.parse import quote

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}

BASE_URL = "https://www.womanandhome.com"
SEARCH_URL = "https://www.womanandhome.com/search/?searchTerm={query}"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# =========================================================
# Helper Functions
# =========================================================

def _safe_text(element):
    if not element:
        return None

    text = element.get_text(" ", strip=True)
    return text if text else None


def _normalize_url(url):
    if not url:
        return None

    if url.startswith("http"):
        return url

    return f"{BASE_URL}{url}"


def _parse_date(date_str):
    if not date_str:
        return None

    try:
        return datetime.fromisoformat(
            date_str.replace("Z", "+00:00")
        ).isoformat()
    except Exception:
        return None


# =========================================================
# Link Collection Logic
# =========================================================

def _collect_article_cards(page):
    """
    Collect article blocks from the search results page.

    Example structure found in HTML:
    - a.listing__link
    - div.listing__title
    - span.listing__text--author
    - time[datetime]
    """

    soup = BeautifulSoup(page.content(), "html.parser")

    cards = soup.select("a.listing__link")

    results = []
    seen_urls = set()

    for card in cards:
        try:
            url = _normalize_url(card.get("href"))

            if not url or url in seen_urls:
                continue

            seen_urls.add(url)

            title = _safe_text(
                card.select_one("div.listing__title")
            )

            author = _safe_text(
                card.select_one("span.listing__text--author")
            )

            time_tag = card.select_one("time[datetime]")
            published_date = None

            if time_tag:
                published_date = _parse_date(
                    time_tag.get("datetime")
                )

            synopsis = _safe_text(
                card.select_one(
                    "p.listing__text--synopsis, "
                    "p.listing__text--strapline"
                )
            )

            results.append({
                "url": url,
                "title": title,
                "author": author,
                "published_date": published_date,
                "synopsis": synopsis,
            })

        except Exception:
            continue

    return results


# =========================================================
# Article Scraping Logic
# =========================================================

def _scrape_article(page, article_meta, start_date, end_date):
    try:
        published_date = article_meta.get("published_date")

        # Date filtering
        if published_date:
            try:
                published_dt = datetime.fromisoformat(
                    published_date.replace("Z", "+00:00")
                ).replace(tzinfo=None)

                if published_dt < start_date or published_dt > end_date:
                    return None

            except Exception:
                pass

        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=60000
        )

        page.wait_for_timeout(2500)

        soup = BeautifulSoup(page.content(), "html.parser")

        # =====================================================
        # FIND ARTICLE ROOT
        # =====================================================

        article_root = (
            soup.select_one("article")
            or soup.select_one("main")
            or soup
        )

        # =====================================================
        # EXTRACT PARAGRAPHS
        # =====================================================

        paragraphs = []
        seen = set()

        for p in article_root.select("p"):
            text = p.get_text(" ", strip=True)

            if not text:
                continue

            # Remove tiny fragments
            if len(text) < 40:
                continue

            lower = text.lower()

            # Remove junk/UI text
            junk_patterns = [
                "sign up",
                "newsletter",
                "affiliate",
                "advertisement",
                "recommended videos",
                "read more",
                "you may like",
                "follow us",
                "whatsapp",
                "privacy policy",
                "terms and conditions",
            ]

            if any(j in lower for j in junk_patterns):
                continue

            # Deduplicate
            if text in seen:
                continue

            seen.add(text)
            paragraphs.append(text)

        content = "\n\n".join(paragraphs).strip()

        # Fallback to synopsis if needed
        if not content:
            content = article_meta.get("synopsis")

        return {
            "source": "womanandhome",
            "title": article_meta.get("title"),
            "url": article_meta.get("url"),
            "published_date": article_meta.get("published_date"),
            "author": article_meta.get("author"),
            "content": content if content else None,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


# =========================================================
# Internal Scraper Function
# =========================================================

def _run_scraper(start_date, end_date, query, headless):
    articles = []

    search_url = SEARCH_URL.format(
        query=quote(query)
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 900},
        )

        page = context.new_page()

        try:
            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000
            )

            page.wait_for_timeout(3000)

        except Exception:
            browser.close()
            return []

        article_cards = _collect_article_cards(page)

        for article_meta in article_cards:
            try:
                article = _scrape_article(
                    page=page,
                    article_meta=article_meta,
                    start_date=start_date,
                    end_date=end_date,
                )

                if article:
                    articles.append(article)

            except Exception:
                continue

        browser.close()

    return articles


# =========================================================
# Public Entrypoint
# =========================================================

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    """
    Main orchestrator entrypoint.
    """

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


# =========================================================
# Local Testing
# =========================================================

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2024, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=True,
    )

    print(f"Collected {len(data)} articles")

    for article in data:
        print(article)

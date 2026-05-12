from datetime import datetime
from urllib.parse import quote
import re

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
    "max_articles": 10,
}

BASE_URL = "https://www.nytimes.com"
SEARCH_URL = "https://www.nytimes.com/wirecutter/search/?s={query}"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

# -------------------------------------------------------------------
# Expandable keyword matrix
# -------------------------------------------------------------------

KEYWORD_MATRIX = [
    [
        "foreo",
        "foreo's",
        "foreos",
        "foreo bear",
        "bear 2",
        "foreo luna",
    ]
]


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

def _text(el):
    return el.get_text(" ", strip=True) if el else None


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _matches_keywords(text: str) -> bool:
    """
    Checks article content/title against keyword matrix.
    """

    normalized = _normalize(text)

    for group in KEYWORD_MATRIX:
        for keyword in group:

            pattern = r"\b" + re.escape(keyword.lower()) + r"\b"

            if re.search(pattern, normalized):
                return True

    return False


def _parse_search_date(raw: str) -> datetime | None:
    try:
        cleaned = (
            raw
            .replace("Updated", "")
            .replace("Published", "")
            .strip()
        )

        return datetime.strptime(
            cleaned,
            "%B %d, %Y"
        )

    except Exception:
        return None


# -------------------------------------------------------------------
# Collect ONLY real search result cards
# -------------------------------------------------------------------

def _collect_links(
    page,
    query: str,
    start_date: datetime,
    end_date: datetime,
    max_articles: int,
) -> list[str]:

    url = SEARCH_URL.format(
        query=quote(query)
    )

    try:
        page.goto(
            url,
            wait_until="networkidle",
            timeout=60000,
        )

        # wait for search cards
        page.wait_for_selector(
            '[data-testid="article"]',
            timeout=15000,
        )

        page.wait_for_timeout(3000)

    except Exception:
        return []

    soup = BeautifulSoup(
        page.content(),
        "html.parser"
    )

    results = []
    seen = set()

    # IMPORTANT:
    # ONLY actual search cards
    cards = soup.select(
        '[data-testid="article"]'
    )

    for card in cards:

        try:
            anchor = card.select_one(
                'a[href*="/wirecutter/reviews/"]'
            )

            date_el = card.select_one(
                '[data-testid="date-updated"]'
            )

            if not anchor or not date_el:
                continue

            parsed_date = _parse_search_date(
                _text(date_el)
            )

            if not parsed_date:
                continue

            # DATE FILTER FIRST
            if not (
                start_date <= parsed_date <= end_date
            ):
                continue

            href = anchor.get("href")

            if not href:
                continue

            if href.startswith("/"):
                href = BASE_URL + href

            if href in seen:
                continue

            seen.add(href)
            results.append(href)

            if len(results) >= max_articles:
                break

        except Exception:
            continue

    return results


# -------------------------------------------------------------------
# Article scraper
# -------------------------------------------------------------------

def _scrape_article(
    page,
    url: str,
) -> dict | None:

    try:
        page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(2000)

        soup = BeautifulSoup(
            page.content(),
            "html.parser"
        )

        title = _text(
            soup.find("h1")
        )

        time_tag = soup.find("time")

        published_date = (
            time_tag.get("datetime")
            if time_tag
            else None
        )

        author = None

        for selector in [
            '[data-testid="byline-author"]',
            'a[rel="author"]',
        ]:

            el = soup.select_one(selector)

            if el:
                author = _text(el)
                break

        paragraphs = []

        article = soup.find("article")

        if article:

            for p in article.find_all("p"):

                txt = _text(p)

                if txt:
                    paragraphs.append(txt)

        content = (
            "\n\n".join(paragraphs)
            if paragraphs
            else None
        )

        # -----------------------------------------------------------
        # REAL keyword verification happens HERE
        # -----------------------------------------------------------

        verification_text = " ".join([
            title or "",
            content or "",
        ])

        if not _matches_keywords(
            verification_text
        ):
            return None

        return {
            "source": "wirecutter",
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
# Internal runner
# -------------------------------------------------------------------

def _run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
    max_articles: int,
) -> list[dict]:

    results = []

    try:
        with sync_playwright() as p:

            browser = p.chromium.launch(
                headless=headless
            )

            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={
                    "width": 1440,
                    "height": 900,
                },
            )

            page = context.new_page()

            # STEP 1:
            # Get recent article links
            links = _collect_links(
                page=page,
                query=query,
                start_date=start_date,
                end_date=end_date,
                max_articles=max_articles,
            )

            # STEP 2:
            # Scrape article + verify keywords
            for url in links:

                article = _scrape_article(
                    page=page,
                    url=url,
                )

                if article:
                    results.append(article)

            browser.close()

    except Exception:
        return []

    return results


# -------------------------------------------------------------------
# Public Entrypoint
# -------------------------------------------------------------------

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> list[dict]:

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=kwargs.get(
            "query",
            DEFAULT_CONFIG["query"],
        ),
        headless=kwargs.get(
            "headless",
            DEFAULT_CONFIG["headless"],
        ),
        max_articles=kwargs.get(
            "max_articles",
            DEFAULT_CONFIG["max_articles"],
        ),
    )


# -------------------------------------------------------------------
# Local test
# -------------------------------------------------------------------

if __name__ == "__main__":

    from datetime import timedelta

    data = scrape(
        start_date=datetime.utcnow() - timedelta(days=60),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=True,
    )

    print(f"\nCollected {len(data)} articles\n")

    for article in data:

        print("-" * 80)
        print("TITLE :", article["title"])
        print("DATE  :", article["published_date"])
        print("URL   :", article["url"])

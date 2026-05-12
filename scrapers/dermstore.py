from datetime import datetime
from typing import List, Dict
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright


BASE_URL = "https://www.dermstore.com"
SEARCH_URL = "https://www.dermstore.com/blog/search/?q={query}"


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True
}


# -----------------------------
# 1. Helper Functions
# -----------------------------
def _safe_get(d, *keys):
    """Safely traverse nested dict"""
    try:
        for k in keys:
            d = d[k]
        return d
    except:
        return None


def _is_within_date_range(date_str: str, start_date: datetime, end_date: datetime) -> bool:
    if not date_str:
        return True

    try:
        parsed = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return start_date <= parsed <= end_date
    except:
        return True


def _format_article(item: dict) -> Dict:
    """Normalize API response into required schema"""
    return {
        "source": "dermstore",
        "title": _safe_get(item, "title"),
        "url": urljoin(BASE_URL, _safe_get(item, "url") or ""),
        "published_date": _safe_get(item, "publishedDate"),
        "author": _safe_get(item, "author", "name"),
        "content": None,  # not available in search API
        "summary": None,
        "keywords": [],
        "scraped_at": datetime.utcnow().isoformat()
    }


# -----------------------------
# 2. GraphQL Capture Logic
# -----------------------------
def _capture_search_results(page) -> List[dict]:
    results = []

    def handle_response(response):
        try:
            if "graphql" in response.url:
                data = response.json()

                # Attempt to locate blog search results in response
                # (structure may vary slightly → keep flexible)
                articles = (
                    _safe_get(data, "data", "searchBlogs", "items") or
                    _safe_get(data, "data", "blogSearch", "items") or
                    []
                )

                for item in articles:
                    results.append(item)

        except:
            pass

    page.on("response", handle_response)
    return results


# -----------------------------
# 3. Fallback DOM Extraction (SAFE)
# -----------------------------
def _fallback_dom_links(page) -> List[str]:
    links = []

    try:
        # STRICT selector → only actual cards
        cards = page.locator("[data-testid='blog-card'] a")

        for i in range(cards.count()):
            href = cards.nth(i).get_attribute("href")
            if href:
                links.append(urljoin(BASE_URL, href))

    except:
        return []

    return list(set(links))


# -----------------------------
# 4. Article Scraping (optional detail fetch)
# -----------------------------
def _scrape_article(context, url: str, start_date: datetime, end_date: datetime) -> Dict | None:
    page = context.new_page()

    try:
        page.goto(url, timeout=30000)
        page.wait_for_load_state("domcontentloaded")

        title = page.locator("h1").first.inner_text() if page.locator("h1").count() else None
        author = page.locator("[rel='author']").first.inner_text() if page.locator("[rel='author']").count() else None
        published_date = page.locator("time").first.get_attribute("datetime") if page.locator("time").count() else None

        if not _is_within_date_range(published_date, start_date, end_date):
            return None

        paragraphs = page.locator("article p")
        content = "\n".join([
            paragraphs.nth(i).inner_text().strip()
            for i in range(paragraphs.count())
        ]) if paragraphs.count() > 0 else None

        return {
            "source": "dermstore",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat()
        }

    except:
        return None

    finally:
        page.close()


# -----------------------------
# 5. Internal Scraper
# -----------------------------
def _run_scraper(start_date: datetime, end_date: datetime, query: str, headless: bool) -> List[Dict]:
    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )

        page = context.new_page()

        # 👇 attach GraphQL listener BEFORE navigation
        api_results = _capture_search_results(page)

        try:
            url = SEARCH_URL.format(query=query)
            page.goto(url, timeout=30000)

            page.wait_for_load_state("networkidle")

            # -----------------------------
            # HARD CHECK: No results message
            # -----------------------------
            if page.locator("text=There are no results").count() > 0:
                return []

            # -----------------------------
            # PRIORITY 1: API results
            # -----------------------------
            if api_results:
                for item in api_results:
                    article = _format_article(item)

                    if _is_within_date_range(article["published_date"], start_date, end_date):
                        results.append(article)

                return results

            # -----------------------------
            # PRIORITY 2: DOM fallback
            # -----------------------------
            links = _fallback_dom_links(page)

            for link in links:
                try:
                    article = _scrape_article(context, link, start_date, end_date)
                    if article:
                        results.append(article)
                except:
                    continue

        except:
            return []

        finally:
            browser.close()

    return results


# -----------------------------
# 6. Public Entrypoint
# -----------------------------
def scrape(start_date: datetime, end_date: datetime, **kwargs) -> List[Dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(start_date, end_date, query, headless)


# -----------------------------
# Optional Local Testing
# -----------------------------
if __name__ == "__main__":
    from datetime import datetime

    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow()
    )

    print(f"Collected {len(data)} articles")

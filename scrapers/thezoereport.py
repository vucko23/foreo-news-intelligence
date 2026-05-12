from datetime import datetime
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

BASE_URL = "https://www.thezoereport.com"

DEFAULT_CONFIG = {
    "query": "skincare",
    "headless": True
}


# -------------------------------
# 1. Helper Functions
# -------------------------------
def _get_soup(page):
    return BeautifulSoup(page.content(), "html.parser")


def _safe_text(el):
    return el.get_text(strip=True) if el else None


def _is_valid_article_link(href: str) -> bool:
    if not href.startswith("/"):
        return False

    parts = href.strip("/").split("/")

    # Must have at least section + slug
    if len(parts) < 2:
        return False

    # Avoid non-article paths
    blacklist = ["search", "tag", "author", "newsletter"]
    if any(b in href for b in blacklist):
        return False

    return True


def _has_no_results(soup):
    text = soup.get_text(" ", strip=True).lower()
    return "no results" in text or "no results found" in text


# -------------------------------
# 2. Link Collection Logic
# -------------------------------
def _collect_article_links(page, query):
    results = []

    def handle_response(response):
        try:
            url = response.url

            # 🎯 Capture ONLY search API calls
            if "search" in url or "algolia" in url:
                if response.status == 200:
                    data = response.json()

                    # 🔥 Try extracting articles (structure may vary)
                    hits = None

                    if isinstance(data, dict):
                        if "hits" in data:
                            hits = data["hits"]
                        elif "results" in data:
                            hits = data["results"]

                    if hits:
                        for item in hits:
                            link = item.get("url") or item.get("link")
                            if link:
                                results.append(link)

        except Exception:
            pass

    try:
        page.on("response", handle_response)

        url = f"{BASE_URL}/search?q={query}"
        page.goto(url, timeout=60000)

        # wait for API calls to complete
        page.wait_for_timeout(5000)

        return list(set(results))

    except Exception:
        return []


# -------------------------------
# 3. Article Scraping Logic
# -------------------------------
def _scrape_article(page, url, start_date, end_date):
    try:
        page.goto(url, timeout=60000)
        page.wait_for_timeout(3000)

        soup = _get_soup(page)

        # Title
        title = _safe_text(soup.find("h1"))

        # Author
        author = None
        author_tag = soup.find("address")
        if author_tag:
            author = _safe_text(author_tag)
            if author and "by" in author.lower():
                author = author.replace("by", "").strip()

        # Published Date
        published_date = None
        time_tag = soup.find("time")
        if time_tag and time_tag.has_attr("datetime"):
            published_date = time_tag["datetime"]

        # Date filtering
        if published_date:
            try:
                dt = datetime.fromisoformat(published_date.replace("Z", ""))
                if dt < start_date or dt > end_date:
                    return None
            except Exception:
                pass

        # Content
        paragraphs = soup.select("p")
        content = " ".join(
            p.get_text(strip=True) for p in paragraphs if p.get_text(strip=True)
        )

        if content:
            content = content[:15000]  # safety cap

        return {
            "source": "thezoereport",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat()
        }

    except Exception:
        return None


# -------------------------------
# 4. Internal Scraper Function
# -------------------------------
def _run_scraper(start_date, end_date, query, headless):
    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )

        page = context.new_page()

        links = _collect_article_links(page, query)

        if not links:
            browser.close()
            return []

        for link in links:
            article = _scrape_article(page, link, start_date, end_date)
            if article:
                results.append(article)

        browser.close()

    return results


# -------------------------------
# 5. Public Entry Point
# -------------------------------
def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    try:
        return _run_scraper(start_date, end_date, query, headless)
    except Exception:
        return []


# -------------------------------
# ▶️ Optional Local Testing
# -------------------------------
if __name__ == "__main__":
    from datetime import datetime

    print("\n=== DEBUG RUN: The Zoe Report Scraper ===\n")

    test_query = "foreo"

    print(f"Query: {test_query}")
    print(f"Search URL: https://www.thezoereport.com/search?q={test_query}\n")

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query=test_query,
        headless=False  # 👈 IMPORTANT: open browser visibly
    )

    print("\n=== RESULT ===")
    print(f"Collected {len(data)} articles\n")

    if data:
        for item in data:
            print(f"{item['title']} -> {item['url']}")
    else:
        print("No articles found (expected if 'no results' is correct)")

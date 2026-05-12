from datetime import datetime
from typing import List, Dict
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright


BASE_URL = "https://www.newbeauty.com"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True
}


# -----------------------------
# Helper Functions
# -----------------------------
def _get_browser(headless: bool):
    return sync_playwright().start().chromium.launch(headless=headless)


def _create_context(browser):
    return browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        )
    )


def _safe_text(locator):
    try:
        return locator.inner_text().strip()
    except:
        return None


# -----------------------------
# Link Collection Logic
# -----------------------------
def _collect_article_links(page) -> List[str]:
    links = set()

    try:
        # All article links follow /view/ pattern
        anchors = page.query_selector_all('a[href^="/view/"]')

        for a in anchors:
            href = a.get_attribute("href")
            if href:
                full_url = urljoin(BASE_URL, href)
                links.add(full_url)

    except:
        pass

    return list(links)


# -----------------------------
# Article Scraping Logic
# -----------------------------
def _parse_article(page, url: str) -> Dict:
    try:
        page.goto(url, timeout=30000)
        page.wait_for_load_state("networkidle")

        # Title
        title = _safe_text(page.query_selector("h1"))

        # Published Date (ISO from datetime attr)
        published_date = None
        try:
            time_el = page.query_selector("time[datetime]")
            if time_el:
                published_date = time_el.get_attribute("datetime")
        except:
            pass

        # Author (visible text span inside author component)
        author = None
        try:
            author_el = page.query_selector("span.cursor-pointer")
            if author_el:
                author = author_el.inner_text().strip()
        except:
            pass

        # Content extraction
        content = None
        try:
            paragraphs = page.query_selector_all("article p")
            content_list = [p.inner_text().strip() for p in paragraphs if p.inner_text().strip()]
            if content_list:
                content = "\n".join(content_list)
        except:
            pass

        return {
            "source": "newbeauty",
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


# -----------------------------
# Internal Scraper Function
# -----------------------------
def _run_scraper(start_date: datetime, end_date: datetime, query: str, headless: bool):
    results = []

    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(headless=headless)
    context = _create_context(browser)
    page = context.new_page()

    try:
        search_url = f"{BASE_URL}/search?q={query}"
        page.goto(search_url, timeout=30000)

        # Wait for results to render
        page.wait_for_selector('a[href^="/view/"]', timeout=10000)

        article_links = _collect_article_links(page)

        for url in article_links:
            try:
                article = _parse_article(page, url)

                if not article:
                    continue

                # Date filtering
                if article["published_date"]:
                    try:
                        pub_dt = datetime.fromisoformat(article["published_date"].replace("Z", "+00:00"))
                        if not (start_date <= pub_dt <= end_date):
                            continue
                    except:
                        pass

                results.append(article)

            except:
                continue

    except:
        return []

    finally:
        context.close()
        browser.close()
        playwright.stop()

    return results


# -----------------------------
# Public Entrypoint
# -----------------------------
def scrape(start_date: datetime, end_date: datetime, **kwargs) -> List[Dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(start_date, end_date, query, headless)


# -----------------------------
# Optional Local Test
# -----------------------------
if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow()
    )

    print(f"Collected {len(data)} articles")
    for d in data:
        print(d)

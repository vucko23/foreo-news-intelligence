from datetime import datetime
from typing import List, Dict
import requests

from playwright.sync_api import sync_playwright


BASE_URL = "https://www.glossy.co"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True
}


# ---------------------------
# Helper Functions
# ---------------------------

def _safe_text(element):
    try:
        return element.inner_text().strip()
    except:
        return None


# ---------------------------
# Fetch posts with dates (KEY)
# ---------------------------

def _fetch_posts(query: str, start_date: datetime, end_date: datetime) -> List[Dict]:
    posts = []
    page = 1

    while True:
        try:
            api_url = (
                f"{BASE_URL}/wp-json/wp/v2/posts"
                f"?search={query}&per_page=20&page={page}&orderby=date&order=desc"
            )

            res = requests.get(api_url, timeout=10)

            if res.status_code != 200:
                break

            data = res.json()

            if not data:
                break

            stop = False

            for item in data:
                try:
                    pub_date = datetime.fromisoformat(item["date"])

                    # 🔥 STOP EARLY when older than needed
                    if pub_date < start_date:
                        stop = True
                        break

                    if start_date <= pub_date <= end_date:
                        posts.append({
                            "url": item["link"],
                            "published_date": item["date"]
                        })

                except:
                    continue

            if stop:
                break

            page += 1

        except:
            break

    return posts


# ---------------------------
# Article Scraping
# ---------------------------

def _scrape_article(context, url: str, published_date: str) -> Dict:
    page = context.new_page()

    try:
        # 🔥 Block heavy resources
        page.route("**/*", lambda route: (
            route.abort() if route.request.resource_type in ["image", "stylesheet", "font"]
            else route.continue_()
        ))

        # 🔥 Fast navigation
        try:
            page.goto(url, timeout=20000, wait_until="domcontentloaded")
        except:
            print("⚠️ Retry...")
            page.goto(url, timeout=20000, wait_until="commit")

        page.wait_for_timeout(1500)

        title = _safe_text(page.query_selector("h1")) or \
                _safe_text(page.query_selector(".title"))

        author = _safe_text(page.query_selector("[rel='author'], .author, .byline"))

        paragraphs = page.query_selector_all("article p, .article-content p")

        content = None
        if paragraphs:
            content = " ".join(
                [p.inner_text().strip() for p in paragraphs if p.inner_text()]
            )

        return {
            "source": "glossy",
            "title": title,
            "url": url,
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat()
        }

    except Exception as e:
        print(f"❌ Failed: {url} | {e}")
        return None

    finally:
        page.close()


# ---------------------------
# Internal Scraper
# ---------------------------

def _run_scraper(start_date: datetime, end_date: datetime, query: str, headless: bool) -> List[Dict]:
    results = []

    # Step 1: Fetch posts WITH dates
    posts = _fetch_posts(query, start_date, end_date)
    print(f"[API filtered] Found {len(posts)} relevant posts")

    if not posts:
        return []

    # Step 2: Scrape ONLY relevant articles
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            )
        )

        for i, post in enumerate(posts, 1):
            print(f"[{i}/{len(posts)}] Scraping: {post['url']}")

            try:
                article = _scrape_article(
                    context,
                    post["url"],
                    post["published_date"]
                )

                if article:
                    results.append(article)

            except:
                continue

        browser.close()

    return results


# ---------------------------
# Public Entrypoint
# ---------------------------

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> List[Dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return _run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless
    )


# ---------------------------
# Local Testing
# ---------------------------

if __name__ == "__main__":
    import json

    data = scrape(
        start_date=datetime(2025, 1, 1),
        end_date=datetime.utcnow()
    )

    print(json.dumps(data, indent=2, ensure_ascii=False))

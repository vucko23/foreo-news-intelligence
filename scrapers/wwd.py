from playwright.sync_api import sync_playwright
from datetime import datetime
import time

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True
}

# ==============================
# HELPERS
# ==============================

def format_date(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def build_search_url(query, start_date, end_date):
    return (
        f"https://wwd.com/search/?q={query}"
        f"&size=n_10_n"
        f"&filters%5B0%5D%5Bfield%5D=date"
        f"&filters%5B0%5D%5Bvalues%5D%5B0%5D%5Bname%5D=date"
        f"&filters%5B0%5D%5Bvalues%5D%5B0%5D%5Bfrom%5D={format_date(start_date)}"
        f"&filters%5B0%5D%5Bvalues%5D%5B0%5D%5Bto%5D={format_date(end_date)}"
        f"&filters%5B0%5D%5Btype%5D=all"
        f"&sort-field=date"
        f"&sort-direction=desc"
    )


# ==============================
# LINK COLLECTION
# ==============================

def get_article_links(page, search_url, max_scrolls=8):
    print("Opening search page...")
    page.goto(search_url, timeout=60000, wait_until="domcontentloaded")

    page.wait_for_timeout(3000)

    links = set()
    last_count = 0
    scroll_count = 0

    while scroll_count < max_scrolls:
        anchors = page.query_selector_all("a")

        for a in anchors:
            href = a.get_attribute("href")

            if not href:
                continue

            if href.startswith("/"):
                href = "https://wwd.com" + href

            if (
                href.startswith("https://wwd.com/")
                and any(
                    section in href
                    for section in [
                        "/beauty-industry-news/",
                        "/fashion-news/",
                        "/business-news/",
                    ]
                )
                and "-" in href
            ):
                links.add(href)

        print(f"Collected {len(links)} links...")

        page.mouse.wheel(0, 3000)
        time.sleep(2)

        if len(links) == last_count:
            break

        last_count = len(links)
        scroll_count += 1

    return list(links)


# ==============================
# ARTICLE SCRAPER
# ==============================

def scrape_article(page, url):
    page.goto(url, timeout=60000, wait_until="domcontentloaded")

    try:
        page.wait_for_selector("h1", timeout=10000)
    except:
        return None

    try:
        title = page.query_selector("h1").inner_text().strip()
    except:
        title = None

    try:
        published_date = page.query_selector("time").get_attribute("datetime")
    except:
        published_date = None

    try:
        article_body = page.query_selector("article")
        paragraphs = article_body.query_selector_all("p") if article_body else []
        content = " ".join([p.inner_text() for p in paragraphs])
    except:
        content = None

    return {
        "source": "wwd",
        "title": title,
        "url": url,
        "published_date": published_date,
        "author": None,
        "content": content,
        "summary": None,
        "keywords": [],
        "scraped_at": datetime.utcnow().isoformat()
    }


# ==============================
# INTERNAL IMPLEMENTATION
# ==============================

def _scrape_wwd(start_date, end_date, query, headless):

    search_url = build_search_url(query, start_date, end_date)

    print("Using URL:")
    print(search_url)

    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        page = browser.new_page(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )

        print("\nCollecting article links...")
        links = get_article_links(page, search_url)

        print(f"\nTotal links found: {len(links)}")

        for i, link in enumerate(links):
            print(f"[{i+1}/{len(links)}] Scraping article...")

            try:
                data = scrape_article(page, link)
                if data:
                    results.append(data)
            except Exception as e:
                print("Error:", e)

        browser.close()

    return results


# ==============================
# PUBLIC ENTRYPOINT (USED BY ORCHESTRATOR)
# ==============================

def scrape(start_date: datetime, end_date: datetime, **kwargs):
    """
    Standardized entrypoint for orchestrator.
    """

    query = kwargs.get("query", "foreo")
    headless = kwargs.get("headless", True)

    return _scrape_wwd(start_date, end_date, query, headless)


# ==============================
# OPTIONAL DIRECT RUN
# ==============================

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2020, 7, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False
    )

    print(f"\nFinal articles collected: {len(data)}")

    for d in data[:2]:
        print("\n---")
        for k, v in d.items():
            print(f"{k}: {str(v)[:120]}")

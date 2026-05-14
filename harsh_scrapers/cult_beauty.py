from __future__ import annotations

from datetime import datetime
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    headless = kwargs.get("headless", True)
    articles = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            page = browser.new_page(user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36")

            try:
                page.goto("https://www.cultbeauty.co.uk/search?q=foreo", timeout=30000)
                page.wait_for_timeout(3000)

                for _ in range(3):
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(2000)

                links = page.query_selector_all("a[href]")
                urls = []
                seen = set()

                for link in links:
                    href = link.get_attribute("href")
                    if not href or href in seen:
                        continue
                    if "cultbeauty.co.uk" not in href:
                        continue
                    if "" and "" not in href:
                        continue
                    if not href.startswith("http") and "https://www.cultbeauty.co.uk":
                        href = "https://www.cultbeauty.co.uk" + href
                    seen.add(href)
                    urls.append(href)

                for url in urls:
                    try:
                        page.goto(url, timeout=30000)
                        page.wait_for_timeout(2000)

                        if "foreo" not in page.inner_text("body").lower():
                            continue

                        published_date = ""
                        for sel in ["time", "[class*='date']", "[class*='publish']"]:
                            el = page.query_selector(sel)
                            if el:
                                published_date = el.get_attribute("datetime") or el.inner_text().strip()
                                break

                        try:
                            dt = datetime.fromisoformat(published_date.replace("Z", "+00:00"))
                            dt_naive = dt.replace(tzinfo=None)
                            if not (start_date <= dt_naive <= end_date):
                                continue
                        except Exception:
                            pass

                        title_el = page.query_selector("h1")
                        title = title_el.inner_text().strip() if title_el else page.title()

                        author = None
                        for sel in ["[class*='author']", "[class*='byline']", "a[href*='/author/']"]:
                            el = page.query_selector(sel)
                            if el:
                                author = el.inner_text().strip()
                                break

                        content = ""
                        for sel in ["article", "[class*='article-body']", "[class*='content']", "main"]:
                            el = page.query_selector(sel)
                            if el:
                                content = el.inner_text().strip()
                                if len(content) > 200:
                                    break

                        articles.append({
                            "source": "cult_beauty",
                            "title": title,
                            "url": url,
                            "published_date": published_date,
                            "author": author,
                            "content": content[:3000],
                            "summary": None,
                            "keywords": [],
                            "scraped_at": datetime.utcnow().isoformat(),
                        })

                    except Exception:
                        continue

            finally:
                browser.close()

    except Exception:
        return []

    return articles


if __name__ == "__main__":
    import json
    data = scrape(
        start_date=datetime(2026, 1, 1),
        end_date=datetime.utcnow(),
    )
    print(json.dumps(data, indent=2, ensure_ascii=False))

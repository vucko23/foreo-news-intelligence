from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

SOURCE_NAME = "mujerhoy"
BASE_URL = "https://www.mujerhoy.com"

DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


# =========================================================
# Helper Functions
# =========================================================

MONTH_MAP = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}


def parse_date(date_str: str) -> datetime | None:
    """
    Parse dates like:
    3/APR. /2026
    """
    try:
        cleaned = (
            date_str.strip()
            .replace(".", "")
            .replace(" ", "")
        )

        parts = cleaned.split("/")

        if len(parts) != 3:
            return None

        day = int(parts[0])
        month = MONTH_MAP.get(parts[1].upper())
        year = int(parts[2])

        if not month:
            return None

        return datetime(year, month, day)

    except Exception:
        return None


def safe_get_text(element):
    if not element:
        return None

    text = element.get_text(" ", strip=True)
    return text if text else None


def build_search_url(query: str) -> str:
    return f"{BASE_URL}/hemeroteca/{query}.html?order=-fecha"


# =========================================================
# Link Collection Logic
# =========================================================

def collect_article_links(page, start_date: datetime, end_date: datetime):
    articles = []

    soup = BeautifulSoup(page.content(), "html.parser")

    cards = soup.select("article.voc-article")

    for card in cards:
        try:
            title_link = card.select_one("h3.voc-title a")

            if not title_link:
                continue

            url = title_link.get("href")

            if not url:
                continue

            url = urljoin(BASE_URL, url)

            title = title_link.get_text(strip=True)

            date_el = card.select_one("span.voc-article-date")
            parsed_date = None

            if date_el:
                parsed_date = parse_date(date_el.get_text(strip=True))

            if parsed_date:
                if parsed_date < start_date or parsed_date > end_date:
                    continue

            articles.append({
                "url": url,
                "title": title,
                "published_date": (
                    parsed_date.isoformat() if parsed_date else None
                ),
            })

        except Exception:
            continue

    return articles


# =========================================================
# Article Scraping Logic
# =========================================================

def scrape_article(page, article_meta: dict):
    try:
        import json

        page.goto(
            article_meta["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )

        page.wait_for_timeout(3000)

        soup = BeautifulSoup(page.content(), "html.parser")

        # -------------------------------------------------
        # TITLE
        # -------------------------------------------------
        title = None

        title_el = (
            soup.select_one("h1")
            or soup.select_one(".voc-title")
        )

        if title_el:
            title = title_el.get_text(" ", strip=True)

        if not title:
            title = article_meta.get("title")

        # -------------------------------------------------
        # AUTHOR
        # -------------------------------------------------
        author = None

        author_selectors = [
            'meta[name="author"]',
            '[class*="author"] a',
            '[class*="author"] span',
            "author a",
            "author span",
        ]

        for selector in author_selectors:
            el = soup.select_one(selector)

            if not el:
                continue

            if el.name == "meta":
                text = el.get("content")
            else:
                text = el.get_text(" ", strip=True)

            if text and len(text) < 100:
                author = text.strip()
                break

        # -------------------------------------------------
        # PUBLISHED DATE
        # -------------------------------------------------
        published_date = article_meta.get("published_date")

        if not published_date:
            date_meta = (
                soup.select_one('meta[property="article:published_time"]')
                or soup.select_one('meta[name="date"]')
            )

            if date_meta:
                published_date = date_meta.get("content")

        # -------------------------------------------------
        # ARTICLE CONTENT
        # -------------------------------------------------
        content = None

        # MujerHoy stores article text in JSON-LD
        json_ld_scripts = soup.find_all(
            "script",
            type="application/ld+json"
        )

        for script in json_ld_scripts:
            try:
                if not script.string:
                    continue

                data = json.loads(script.string)

                # Some pages return list
                if isinstance(data, list):
                    items = data
                else:
                    items = [data]

                for item in items:
                    if not isinstance(item, dict):
                        continue

                    article_body = item.get("articleBody")

                    if (
                        article_body
                        and isinstance(article_body, str)
                        and len(article_body) > 200
                    ):
                        content = article_body.strip()
                        break

                if content:
                    break

            except Exception:
                continue

        # -------------------------------------------------
        # FALLBACK CONTENT EXTRACTION
        # -------------------------------------------------
        if not content:
            content_parts = []

            possible_containers = [
                "article",
                "main",
                '[class*="article-body"]',
                '[class*="content-body"]',
                '[class*="entry-content"]',
            ]

            for selector in possible_containers:
                container = soup.select_one(selector)

                if not container:
                    continue

                paragraphs = container.find_all("p")

                for p in paragraphs:
                    text = p.get_text(" ", strip=True)

                    if not text:
                        continue

                    if len(text) < 40:
                        continue

                    content_parts.append(text)

                if len(content_parts) >= 3:
                    break

            if content_parts:
                content = "\n\n".join(content_parts)

        # -------------------------------------------------
        # RETURN STRUCTURED DATA
        # -------------------------------------------------
        return {
            "source": SOURCE_NAME,
            "title": title,
            "url": article_meta["url"],
            "published_date": published_date,
            "author": author,
            "content": content,
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        }

    except Exception:
        return None


# =========================================================
# Internal Scraper Function
# =========================================================

def run_scraper(start_date: datetime, end_date: datetime, query: str, headless: bool):
    results = []

    search_url = build_search_url(query)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1400, "height": 900},
            )

            page = context.new_page()

            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(3000)

            article_links = collect_article_links(
                page,
                start_date,
                end_date,
            )

            for article_meta in article_links:
                try:
                    article = scrape_article(page, article_meta)

                    if article:
                        results.append(article)

                except Exception:
                    continue

            browser.close()

    except Exception:
        return []

    return results


# =========================================================
# Public Entrypoint
# =========================================================

def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# =========================================================
# Optional Local Testing
# =========================================================

if __name__ == "__main__":
    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0])

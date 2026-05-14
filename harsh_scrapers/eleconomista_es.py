from datetime import datetime
from urllib.parse import quote_plus
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
import re
import time


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://www.eleconomista.es"
SOURCE_NAME = "eleconomista"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# =========================================================
# Helper Functions
# =========================================================

def build_search_url(query: str, page: int = 0) -> str:
    encoded_query = quote_plus(query)

    return (
        "https://www.eleconomista.es/buscador/resultados.php"
        f"?cx=partner-pub-2866707026894500%3A3x0zyny7y13"
        "&cof=FORID%3A10"
        "&ie=UTF-8"
        "&recordatorio=0"
        f"&pagina={page}"
        f"&fondo={encoded_query}"
        "&Enviar=Buscar"
    )


def clean_text(text: str | None) -> str | None:
    if not text:
        return None

    text = re.sub(r"\s+", " ", text).strip()

    return text or None


def make_absolute_url(url: str) -> str:
    if not url:
        return url

    if url.startswith("//"):
        return f"https:{url}"

    if url.startswith("/"):
        return f"{BASE_URL}{url}"

    return url


def parse_date(date_str: str | None) -> str | None:
    """
    Converts:
    2026-05-06T14:28:49+02:00
    into ISO-compatible string.
    """

    if not date_str:
        return None

    try:
        parsed = datetime.fromisoformat(date_str)
        return parsed.isoformat()
    except Exception:
        return None


def is_date_in_range(
    published_date: str | None,
    start_date: datetime,
    end_date: datetime
) -> bool:
    if not published_date:
        return True

    try:
        parsed = datetime.fromisoformat(
            published_date.replace("Z", "+00:00")
        )

        if parsed.tzinfo:
            parsed = parsed.replace(tzinfo=None)

        return start_date <= parsed <= end_date

    except Exception:
        return True


# =========================================================
# Link Collection Logic
# =========================================================

def collect_article_links(page, query: str, max_pages: int = 3) -> list[str]:
    links = set()

    for page_number in range(max_pages):
        try:
            search_url = build_search_url(query=query, page=page_number)

            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000
            )

            page.wait_for_timeout(3000)

            html = page.content()
            soup = BeautifulSoup(html, "html.parser")

            article_anchors = soup.select(
                'a[itemprop="mainEntityOfPage"]'
            )

            for anchor in article_anchors:
                href = anchor.get("href")

                if not href:
                    continue

                full_url = make_absolute_url(href)

                if (
                    "/noticias/" in full_url
                    and full_url.startswith("https://")
                ):
                    links.add(full_url)

        except Exception:
            continue

    return list(links)


# =========================================================
# Article Scraping Logic
# =========================================================

def scrape_article(
    page,
    url: str,
    start_date: datetime,
    end_date: datetime,
) -> dict | None:

    try:
        page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=60000
        )

        page.wait_for_timeout(3000)

        html = page.content()
        soup = BeautifulSoup(html, "html.parser")

        # -----------------------------
        # Title
        # -----------------------------
        title = None

        title_tag = soup.find("h1")

        if title_tag:
            title = clean_text(title_tag.get_text())

        # -----------------------------
        # Author
        # -----------------------------
        author = None

        author_tag = soup.select_one(
            ".Article__authors .breadcrumb-item a"
        )

        if author_tag:
            author = clean_text(author_tag.get_text())

        # -----------------------------
        # Published Date
        # -----------------------------
        published_date = None

        time_tag = soup.select_one(
            'time.timestamp'
        )

        if time_tag:
            published_date = parse_date(
                time_tag.get("datetime")
            )

        # -----------------------------
        # Date Filtering
        # -----------------------------
        if not is_date_in_range(
            published_date,
            start_date,
            end_date
        ):
            return None

        # -----------------------------
        # Content
        # -----------------------------
        content = None

        paragraph_container = soup.select_one(
            ".Article__paragraphGroup"
        )

        if paragraph_container:
            paragraphs = paragraph_container.find_all("p")

            cleaned_paragraphs = []

            for paragraph in paragraphs:
                text = clean_text(paragraph.get_text(" ", strip=True))

                if not text:
                    continue

                cleaned_paragraphs.append(text)

            if cleaned_paragraphs:
                content = "\n\n".join(cleaned_paragraphs)

        # -----------------------------
        # Article Object
        # -----------------------------
        return {
            "source": SOURCE_NAME,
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


# =========================================================
# Internal Scraper Function
# =========================================================

def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> list[dict]:

    results = []

    try:
        with sync_playwright() as p:

            browser = p.chromium.launch(
                headless=headless
            )

            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
                locale="es-ES",
            )

            page = context.new_page()

            # ---------------------------------
            # Collect Links
            # ---------------------------------
            article_links = collect_article_links(
                page=page,
                query=query,
            )

            # ---------------------------------
            # Scrape Articles
            # ---------------------------------
            for article_url in article_links:

                article_data = scrape_article(
                    page=page,
                    url=article_url,
                    start_date=start_date,
                    end_date=end_date,
                )

                if article_data:
                    results.append(article_data)

                time.sleep(1)

            browser.close()

    except Exception:
        return []

    return results


# =========================================================
# Public Scrape Entrypoint
# =========================================================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs
) -> list[dict]:

    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"]
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"]
    )

    return run_scraper(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=headless,
    )


# =========================================================
# Local Testing
# =========================================================

if __name__ == "__main__":

    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
        query="pizza",
        headless=False,
    )

    print(f"Collected {len(data)} articles")

    if data:
        print(data[0])

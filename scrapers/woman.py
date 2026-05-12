# scrapers/woman.py

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


BASE_URL = "https://woman.elperiodico.com"
SECTION_URL = "https://woman.elperiodico.com/belleza/"


# =========================================================
# Helper Functions
# =========================================================

def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def safe_get_text(element) -> Optional[str]:
    if not element:
        return None

    text = element.get_text(" ", strip=True)

    if not text:
        return None

    return normalize_whitespace(text)


def parse_date(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None

    date_str = date_str.strip()

    formats = [
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%d/%m/%Y",
        "%d-%m-%Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except Exception:
            continue

    try:
        return datetime.fromisoformat(
            date_str.replace("Z", "+00:00")
        )
    except Exception:
        return None


def is_within_range(
    article_date: Optional[datetime],
    start_date: datetime,
    end_date: datetime,
) -> bool:

    if not article_date:
        return False

    if article_date.tzinfo:
        article_date = article_date.replace(tzinfo=None)

    return start_date <= article_date <= end_date


def keyword_match(text: str, query: str) -> bool:

    if not text:
        return False

    text = text.lower()
    query = query.lower()

    keyword_matrix = {
        "foreo": [
            "foreo",
            "luna",
            "ufo",
            "bear mini",
            "iris",
            "espada",
            "swedish beauty tech",
            "microcurrent",
            "led mask",
            "cleansing brush",
            "silicone brush",
            "beauty device",
            "facial device",
        ]
    }

    keywords = keyword_matrix.get(query, [query])

    return any(keyword in text for keyword in keywords)


def build_article_object(
    source: str,
    title: Optional[str],
    url: str,
    published_date: Optional[str],
    author: Optional[str],
    content: Optional[str],
) -> Dict:

    return {
        "source": source,
        "title": title,
        "url": url,
        "published_date": published_date,
        "author": author,
        "content": content,
        "summary": None,
        "keywords": [],
        "scraped_at": datetime.utcnow().isoformat(),
    }


# =========================================================
# Link Collection Logic
# =========================================================

def collect_article_links(
    page,
    max_pages: int = 30,
) -> List[str]:

    collected_links = set()

    for current_page in range(1, max_pages + 1):

        try:

            if current_page == 1:
                url = SECTION_URL
            else:
                url = f"{SECTION_URL}page/{current_page}/"

            print("\n================================")
            print(f"SCANNING PAGE {current_page}")
            print("================================")
            print(url)

            page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            time.sleep(3)

            soup = BeautifulSoup(
                page.content(),
                "html.parser",
            )

            links_before = len(collected_links)

            all_links = soup.find_all("a", href=True)

            print(f"Found {len(all_links)} raw links")

            for a in all_links:

                href = a.get("href")

                if not href:
                    continue

                absolute_url = urljoin(
                    BASE_URL,
                    href,
                )

                absolute_url = absolute_url.split("?")[0]

                # Must belong to beauty section
                if "/belleza/" not in absolute_url:
                    continue

                # Skip category root page
                if absolute_url.rstrip("/") == SECTION_URL.rstrip("/"):
                    continue

                # Skip anchors
                if "#" in absolute_url:
                    continue

                # Skip obvious non-articles
                path_parts = [
                    p for p in absolute_url.split("/")
                    if p
                ]

                if len(path_parts) < 5:
                    continue

                collected_links.add(absolute_url)

            new_links = len(collected_links) - links_before

            print(f"Collected {new_links} new article links")
            print(f"Total unique links: {len(collected_links)}")

            # Print sample URLs
            sample_links = list(collected_links)[-5:]

            if sample_links:
                print("\nSample URLs:")

                for idx, sample in enumerate(sample_links, start=1):
                    print(f"{idx}. {sample}")

            # Stop if pagination exhausted
            if new_links == 0 and current_page >= 5:
                print("\nNo new links found. Stopping.")
                break

        except Exception as e:
            print(f"\nPage scan failed: {str(e)}")
            continue

    return list(collected_links)


# =========================================================
# Article Scraping Logic
# =========================================================

def scrape_article(
    page,
    article_url: str,
    start_date: datetime,
    end_date: datetime,
    query: str,
) -> Optional[Dict]:

    try:

        print("\n--------------------------------")
        print("OPENING ARTICLE")
        print("--------------------------------")
        print(article_url)

        page.goto(
            article_url,
            wait_until="domcontentloaded",
            timeout=60000,
        )

        time.sleep(2)

        soup = BeautifulSoup(
            page.content(),
            "html.parser",
        )

        # =================================================
        # TITLE
        # =================================================

        title = None

        title_selectors = [
            "h1",
            ".article-title",
            ".entry-title",
        ]

        for selector in title_selectors:

            el = soup.select_one(selector)

            if el:
                title = safe_get_text(el)

                if title:
                    break

        print(f"Title: {title}")

        # =================================================
        # DATE
        # =================================================

        published_date = None
        parsed_date = None

        date_selectors = [
            'meta[property="article:published_time"]',
            "time",
            ".date",
        ]

        for selector in date_selectors:

            el = soup.select_one(selector)

            if not el:
                continue

            candidate = (
                el.get("content")
                or el.get("datetime")
                or safe_get_text(el)
            )

            parsed = parse_date(candidate)

            if parsed:
                parsed_date = parsed
                published_date = parsed.isoformat()
                break

        print(f"Published Date: {published_date}")

        if not is_within_range(
            parsed_date,
            start_date,
            end_date,
        ):
            print("SKIPPED: Outside date range")
            return None

        # =================================================
        # AUTHOR
        # =================================================

        author = None

        author_selectors = [
            'meta[name="author"]',
            ".author",
            ".article-author",
        ]

        for selector in author_selectors:

            el = soup.select_one(selector)

            if not el:
                continue

            author = (
                el.get("content")
                or safe_get_text(el)
            )

            if author:
                break

        print(f"Author: {author}")

        # =================================================
        # CONTENT EXTRACTION
        # =================================================

        content = None
        content_parts = []

        content_selectors = [
            "article",
            ".article-body",
            ".entry-content",
            ".post-content",
            ".content",
        ]

        for selector in content_selectors:

            container = soup.select_one(selector)

            if not container:
                continue

            paragraphs = container.find_all("p")

            for p in paragraphs:

                text = safe_get_text(p)

                if not text:
                    continue

                if len(text) < 30:
                    continue

                content_parts.append(text)

            if content_parts:
                break

        # Fallback
        if not content_parts:

            paragraphs = soup.find_all("p")

            for p in paragraphs:

                text = safe_get_text(p)

                if not text:
                    continue

                if len(text) < 40:
                    continue

                content_parts.append(text)

        if content_parts:
            content = "\n\n".join(content_parts)

        content_length = len(content or "")

        print(f"Content Length: {content_length}")

        if content:
            preview = content[:300].replace("\n", " ")

            print("\nContent Preview:")
            print(preview)

        # =================================================
        # RELEVANCE FILTERING
        # =================================================

        relevance_blob = " ".join(
            filter(
                None,
                [
                    title or "",
                    content or "",
                ],
            )
        )

        matched = keyword_match(
            relevance_blob,
            query,
        )

        print(f"\nKeyword Match: {matched}")

        if not matched:
            print("SKIPPED: No FOREO relevance")
            return None

        print("SUCCESS: Relevant article found")

        return build_article_object(
            source="woman",
            title=title,
            url=article_url,
            published_date=published_date,
            author=author,
            content=content,
        )

    except Exception as e:

        print(f"\nARTICLE FAILED")
        print(str(e))

        return None


# =========================================================
# Internal Scraper
# =========================================================

def run_scraper(
    start_date: datetime,
    end_date: datetime,
    query: str,
    headless: bool,
) -> List[Dict]:

    articles = []

    try:

        with sync_playwright() as p:

            browser = p.chromium.launch(
                headless=headless,
            )

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/123.0.0.0 Safari/537.36"
                ),
                viewport={
                    "width": 1440,
                    "height": 900,
                },
            )

            page = context.new_page()

            # =================================================
            # Collect Links
            # =================================================

            article_links = collect_article_links(
                page=page,
                max_pages=30,
            )

            print("\n================================")
            print("LINK COLLECTION COMPLETE")
            print("================================")
            print(f"Total links collected: {len(article_links)}")

            # =================================================
            # Scrape Articles
            # =================================================

            for idx, article_url in enumerate(article_links, start=1):

                print("\n================================")
                print(f"ARTICLE {idx}/{len(article_links)}")
                print("================================")

                article = scrape_article(
                    page=page,
                    article_url=article_url,
                    start_date=start_date,
                    end_date=end_date,
                    query=query,
                )

                if article:
                    articles.append(article)

                    print("\nARTICLE SAVED")
                    print(f"Current total: {len(articles)}")

            browser.close()

    except Exception as e:

        print("\nSCRAPER FAILED")
        print(str(e))

        return []

    return articles


# =========================================================
# Public scrape() Entrypoint
# =========================================================

def scrape(
    start_date: datetime,
    end_date: datetime,
    **kwargs,
) -> List[Dict]:

    query = kwargs.get(
        "query",
        DEFAULT_CONFIG["query"],
    )

    headless = kwargs.get(
        "headless",
        DEFAULT_CONFIG["headless"],
    )

    try:

        return run_scraper(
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

    print("\n================================")
    print("RUNNING WOMAN SCRAPER")
    print("================================")

    start_date = datetime(2022, 1, 1)
    end_date = datetime.utcnow()

    query = "foreo"

    print(f"Start Date : {start_date}")
    print(f"End Date   : {end_date}")
    print(f"Query      : {query}")

    data = scrape(
        start_date=start_date,
        end_date=end_date,
        query=query,
        headless=False,
    )

    print("\n================================")
    print("FINAL RESULTS")
    print("================================")

    print(f"Collected {len(data)} articles")

    if data:

        print("\nSample Output:\n")

        from pprint import pprint

        pprint(data[0])

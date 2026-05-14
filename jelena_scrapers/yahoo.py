from __future__ import annotations

from datetime import datetime
from email.utils import parsedate_to_datetime
import feedparser


DEFAULT_CONFIG = {
    "query": "foreo",
}

SKIP_KEYWORDS = [
    "promo codes", "discount codes", "coupon", "coupons",
    "% off", "markets, competition"
]


def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    rss_url = "https://news.google.com/rss/search?q=foreo+site:yahoo.com&hl=en&gl=US&ceid=US:en"

    try:
        feed = feedparser.parse(rss_url)
        articles = []

        for entry in feed.entries:
            try:
                title = entry.get("title", "").lower()

                if any(kw in title for kw in SKIP_KEYWORDS):
                    continue

                pub_date = parsedate_to_datetime(entry.get("published", ""))
                pub_date_naive = pub_date.replace(tzinfo=None)

                if not (start_date <= pub_date_naive <= end_date):
                    continue

                url = entry.get("link", "")
                if not url:
                    continue

                articles.append({
                    "source": "yahoo",
                    "title": entry.get("title", ""),
                    "url": url,
                    "published_date": pub_date.isoformat(),
                    "author": None,
                    "content": entry.get("summary", "")[:3000],
                    "summary": None,
                    "keywords": [],
                    "scraped_at": datetime.utcnow().isoformat(),
                })

            except Exception:
                continue

        return articles

    except Exception:
        return []


if __name__ == "__main__":
    import json
    data = scrape(
        start_date=datetime(2022, 1, 1),
        end_date=datetime.utcnow(),
    )
    print(f"Collected {len(data)} articles")
    for a in data[:5]:
        print(a["title"])

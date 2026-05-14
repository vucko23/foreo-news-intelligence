from __future__ import annotations

from datetime import datetime
import requests


DEFAULT_CONFIG = {
    "query": "foreo",
}

API_KEY = "d2hcfnzXkpDqAZTaTbMPpH5ABwNQR9GfF08ymLN1MFjKK8Nw"


def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    try:
        url = "https://api.nytimes.com/svc/search/v2/articlesearch.json"
        params = {
            "q": "FOREO",
            "begin_date": start_date.strftime("%Y%m%d"),
            "end_date": end_date.strftime("%Y%m%d"),
            "sort": "newest",
            "api-key": API_KEY
        }

        response = requests.get(url, params=params, timeout=10)
        data = response.json()

        if data.get("status") != "OK":
            return []

        docs = data.get("response", {}).get("docs") or []
        articles = []

        for doc in docs:
            try:
                title = doc.get("headline", {}).get("main", "")
                content = doc.get("abstract", "") or doc.get("snippet", "")

                if "foreo" not in title.lower() and "foreo" not in content.lower():
                    continue

                article_url = doc.get("web_url", "")
                if not article_url:
                    continue

                articles.append({
                    "source": "nytimes",
                    "title": title,
                    "url": article_url,
                    "published_date": doc.get("pub_date", ""),
                    "author": doc.get("byline", {}).get("original", None),
                    "content": content[:3000],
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
        start_date=datetime(2026, 1, 1),
        end_date=datetime.utcnow(),
    )
    print(json.dumps(data, indent=2, ensure_ascii=False))

# Scraper Integration Guide

This guide is for teammates who are building additional scrapers that should run with `orchestrator.py`.

The orchestrator automatically scans the team scraper folders, imports every `.py` file, and runs files that expose a public `scrape` function.

## Where To Put The File

Put production-ready scrapers here:

```text
harsh_scrapers/
jelena_scrapers/
jakub_scrapers/
```

Use this naming style:

```text
team_scraper_folder/source_name.py
```

Prefer lowercase names with underscores, for example:

```text
jelena_scrapers/vogue_business.py
jakub_scrapers/beauty_independent.py
```

Do not put unfinished scrapers in any team scraper folder, because the orchestrator will try to load them. Put drafts in `incomplete_scrappers/`.

## Required Public Function

Every scraper must expose this function:

```python
def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    ...
```

The orchestrator calls it like this:

```python
results = scrape(start_date, end_date, **DEFAULT_CONFIG)
```

So the function must:

- Accept `start_date`
- Accept `end_date`
- Accept `**kwargs`
- Return a list of article dictionaries
- Return an empty list `[]` if nothing is found or if the scraper fails
- Never require manual input
- Avoid raising uncaught exceptions

## Optional DEFAULT_CONFIG

Add `DEFAULT_CONFIG` near the top of the scraper if you want the orchestrator to pass default settings.

Example:

```python
DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
    "max_pages": 10,
}
```

If `DEFAULT_CONFIG` is missing, the orchestrator passes no extra config.

## Required Article JSON Output

Each article dictionary must use these keys:

```python
{
    "source": "source_name",
    "title": "Article title",
    "url": "https://example.com/article",
    "published_date": "2026-05-01T10:30:00+00:00",
    "author": "Author Name",
    "content": "Full article text...",
    "summary": None,
    "keywords": [],
    "scraped_at": "2026-05-12T14:30:00",
}
```

Field requirements:

- `source`: Short stable source name, such as `metro`, `sheerluxe`, or `vogue_business`.
- `title`: Article headline as a string.
- `url`: Canonical article URL. This is used for deduplication and must be present.
- `published_date`: ISO-style date string. Include timezone if available.
- `author`: Author name, or `None` if unavailable.
- `content`: Clean readable article text. Avoid navigation, cookie text, ads, and unrelated page content.
- `summary`: Use `None`. The enrichment step fills this later.
- `keywords`: Use `[]`. The enrichment step fills this later.
- `scraped_at`: Current scrape timestamp, usually `datetime.utcnow().isoformat()`.

## Date Filtering

Scrapers should only return articles where:

```python
start_date <= published_date <= end_date
```

If the website shows newest articles first, stop paging once articles are older than `start_date`.

If a date cannot be parsed, skip that article.

## Error Handling

The orchestrator already catches scraper-level failures, but each scraper should still be defensive.

Recommended behavior:

- If one article fails, skip that article and continue.
- If the whole scraper fails, return `[]`.
- Use timeouts for browser or network operations.
- Close Playwright browsers/contexts/pages in `finally` blocks.

## Minimal Template

```python
from __future__ import annotations

from datetime import datetime


DEFAULT_CONFIG = {
    "query": "foreo",
    "headless": True,
}


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None

    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue

    return None


def _in_range(date_value: str | None, start_date: datetime, end_date: datetime) -> bool:
    parsed = _parse_date(date_value)

    if not parsed:
        return False

    if parsed.tzinfo:
        parsed = parsed.replace(tzinfo=None)

    return start_date <= parsed <= end_date


def scrape(start_date: datetime, end_date: datetime, **kwargs) -> list[dict]:
    query = kwargs.get("query", DEFAULT_CONFIG["query"])
    headless = kwargs.get("headless", DEFAULT_CONFIG["headless"])

    try:
        articles = []

        # 1. Search the site for query.
        # 2. Collect article URLs and dates.
        # 3. Skip URLs outside start_date/end_date.
        # 4. Open each article and extract title, author, content, date.

        articles.append({
            "source": "example_source",
            "title": "Example article",
            "url": "https://example.com/article",
            "published_date": "2026-05-01T10:30:00+00:00",
            "author": None,
            "content": "Clean article text goes here.",
            "summary": None,
            "keywords": [],
            "scraped_at": datetime.utcnow().isoformat(),
        })

        return articles

    except Exception:
        return []
```

## Local Test Block

Add this at the bottom so teammates can test their scraper directly:

```python
if __name__ == "__main__":
    import json

    data = scrape(
        start_date=datetime(2026, 1, 1),
        end_date=datetime.utcnow(),
        query="foreo",
        headless=True,
    )

    print(json.dumps(data, indent=2, ensure_ascii=False))
```

Run:

```bash
python3 jelena_scrapers/source_name.py
```

## Orchestrator Compatibility Checklist

Before sending a scraper for integration, confirm:

- The file is in `harsh_scrapers/`, `jelena_scrapers/`, or `jakub_scrapers/`.
- The file has a public `scrape(start_date, end_date, **kwargs)` function.
- The scraper returns `list[dict]`.
- Every article has `source`, `title`, `url`, `published_date`, `author`, `content`, `summary`, `keywords`, and `scraped_at`.
- `url` is never empty.
- `summary` is `None`.
- `keywords` is `[]`.
- The scraper filters by `start_date` and `end_date`.
- The scraper returns `[]` on failure.
- The scraper can run headless.
- The scraper does not require edits to `orchestrator.py`.

## How The Orchestrator Finds It

No registration step is needed.

When `python3 orchestrator.py` runs, it:

1. Lists all `.py` files in `harsh_scrapers/`, `jelena_scrapers/`, and `jakub_scrapers/`.
2. Imports each file by path.
3. Skips files without a `scrape` function.
4. Reads `DEFAULT_CONFIG` if present.
5. Calls `scrape(start_date, end_date, **DEFAULT_CONFIG)`.
6. Deduplicates by `url`.
7. Inserts articles into `scraped_data.db`.
8. Runs enrichment for summary, keywords, sentiment, and insights.

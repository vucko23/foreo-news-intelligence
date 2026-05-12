# FOREO News Intelligence Platform

This project scrapes news and editorial coverage about FOREO, stores the articles in SQLite, enriches them with keywords, summaries, sentiment, and business insights, and exposes the results through a lightweight dashboard.

The scraper files live in `scrapers/`. The orchestrator discovers and runs them automatically. Do not edit scraper files unless you are working on a specific scraper.

## Project Structure

```text
.
├── orchestrator.py          # Runs all scrapers, saves articles, enriches data
├── dashboard.py             # Local business intelligence dashboard
├── enrichment.py            # Summary, keyword, sentiment, and insight enrichment
├── scraped_data.db          # SQLite database
├── database/
│   └── db.py                # DB setup and insert helpers
├── scrapers/                # Production scrapers loaded by orchestrator.py
└── incomplete_scrappers/    # Draft/incomplete scrapers not loaded by orchestrator.py
```

## Database

The main table is `articles`.

Important columns:

- `source`
- `title`
- `url`
- `published_date`
- `author`
- `content`
- `summary`
- `keywords`
- `scraped_at`
- `sentiment_label`
- `sentiment_score`
- `sentiment_rationale`
- `business_insights`

`url` is unique, so duplicate articles are ignored during insert.

## Configure LLM Enrichment

The project can use Ollama for summary, keywords, sentiment, and Q&A.

Edit `.env`:

```env
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1
ENRICHMENT_LIMIT=200
```

If `OLLAMA_MODEL` is empty, the system uses local fallback logic. The fallback is useful for development, but Ollama will give better summaries and business insights.

## Run The Full Pipeline

Run all scrapers from the default start date, `2026-01-01`:

```bash
python3 orchestrator.py
```

Run all scrapers from a specific date:

```bash
python3 orchestrator.py 2026 1 1
```

Run scraping but skip enrichment:

```bash
python3 orchestrator.py 2026 1 1 --skip-enrichment
```

Rebuild enrichment for existing articles too:

```bash
python3 orchestrator.py 2026 1 1 --force-enrichment
```

## Run Only Enrichment

This is useful after changing `.env` or switching Ollama models.

```bash
python3 -c 'from enrichment import enrich_articles; enrich_articles(force=True)'
```

## Run The Dashboard

```bash
python3 dashboard.py --port 8765
```

Open:

[http://127.0.0.1:8765](http://127.0.0.1:8765)

The dashboard includes:

- Start-date filtering
- Search
- Sentiment and source filters
- Coverage over time
- Sentiment mix
- Top sources
- Strategic keywords
- Article-level summaries and sentiment
- Q&A over the article database
- A refresh button that runs `orchestrator.py` from the selected start date

## Dependencies

The dashboard and enrichment layer use Python standard library modules.

The scrapers may require packages such as:

```bash
pip install beautifulsoup4 playwright
python3 -m playwright install chromium
```

Some scrapers may need additional packages depending on how they were written.

## Adding New Scrapers

To add a new production scraper, place a `.py` file in `scrapers/` and implement the public `scrape(start_date, end_date, **kwargs)` function.

Read [SCRAPER_INTEGRATION.md](SCRAPER_INTEGRATION.md) for the exact contract and template.

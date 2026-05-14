# FOREO News Intelligence Platform

This project scrapes news and editorial coverage about FOREO, stores the articles in SQLite, enriches them with keywords, summaries, sentiment, and business insights, and exposes the results through a lightweight dashboard.

The scraper files live in three team folders: `harsh_scrapers/`, `jelena_scrapers/`, and `jakub_scrapers/`. The orchestrator discovers and runs `.py` files from all three folders automatically.

## Project Structure

```text
.
├── orchestrator.py          # Runs all scrapers, saves articles, enriches data
├── dashboard.py             # Local business intelligence dashboard
├── enrichment.py            # Summary, keyword, sentiment, and insight enrichment
├── database/
│   └── db.py                # DB setup and insert helpers
├── harsh_scrapers/          # Harsh's production scrapers
├── jelena_scrapers/         # Jelena's production scrapers
├── jakub_scrapers/          # Jakub's production scrapers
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
- `product_mentions`
- `relevance_score`
- `impact_category`
- `impact_rationale`
- `opportunity_score`
- `risk_score`
- `theme_cluster`
- `article_embedding`

`url` is unique, so duplicate articles are ignored during insert.

## Configure LLM Enrichment

The project can use Ollama for summary, keywords, sentiment, and Q&A.

Edit `.env`:

```env
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1
OLLAMA_EMBEDDING_MODEL=nomic-embed-text
ENRICHMENT_LIMIT=200
```

If `OLLAMA_MODEL` is empty, the system uses local fallback logic. The fallback is useful for development, but Ollama will give better summaries and business insights.

If `OLLAMA_EMBEDDING_MODEL` is set, article embeddings are stored during enrichment and dashboard Q&A uses vector similarity before generating an answer. If it is empty, Q&A falls back to local semantic keyword ranking.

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
- Executive brief and recommended actions
- Product mention tracker
- Business impact categories
- Theme clusters
- Source value ranking
- PR opportunity feed
- Risk monitor
- Channel-based article browsing with channel search suggestions
- Article-level summaries and sentiment for the selected channel
- Q&A over the article database
- A refresh button that runs `orchestrator.py` from the selected start date

## Dependencies

The dashboard and enrichment layer use Python standard library modules.

Install the Python dependencies:

```bash
pip install -r requirements.txt
python3 -m playwright install chromium
```

Some scrapers may need additional packages depending on how they were written.

## Adding New Scrapers

To add a new production scraper, place a `.py` file in the correct team folder and implement the public `scrape(start_date, end_date, **kwargs)` function.

Read [SCRAPER_INTEGRATION.md](SCRAPER_INTEGRATION.md) for the exact contract and template.

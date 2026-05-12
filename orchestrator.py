import os
import logging
import importlib
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

from database.db import init_db, insert_articles
from enrichment import enrich_articles
import argparse

# =========================================================
# CONFIG
# =========================================================

SCRAPERS_FOLDER = "scrapers"

MAX_WORKERS = 5

# =========================================================
# CLI ARGUMENTS
# =========================================================

DEFAULT_START_DATE = datetime(2026, 1, 1)


def parse_arguments():

    parser = argparse.ArgumentParser(
        description="Run all scrapers"
    )

    parser.add_argument(
        "year",
        nargs="?",
        type=int,
        help="Start year"
    )

    parser.add_argument(
        "month",
        nargs="?",
        type=int,
        help="Start month"
    )

    parser.add_argument(
        "day",
        nargs="?",
        type=int,
        help="Start day"
    )

    parser.add_argument(
        "--skip-enrichment",
        action="store_true",
        help="Skip keyword, summary, and sentiment enrichment"
    )

    parser.add_argument(
        "--force-enrichment",
        action="store_true",
        help="Rebuild enrichment fields for existing articles too"
    )

    args = parser.parse_args()

    # If all arguments provided
    if args.year and args.month and args.day:
        start_date = datetime(
            args.year,
            args.month,
            args.day
        )

    # Otherwise use default
    else:
        start_date = DEFAULT_START_DATE

    return start_date, args.skip_enrichment, args.force_enrichment


# =========================================================
# LOGGING
# =========================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger(__name__)


# =========================================================
# LOAD SCRAPERS
# =========================================================

def load_scrapers():
    scrapers = []

    for file in os.listdir(SCRAPERS_FOLDER):

        if not file.endswith(".py"):
            continue

        if file == "__init__.py":
            continue

        module_name = file[:-3]
        module_path = f"{SCRAPERS_FOLDER}.{module_name}"

        try:
            module = importlib.import_module(module_path)

            if not hasattr(module, "scrape"):
                logger.warning(f"{module_name} skipped (missing scrape function)")
                continue

            config = getattr(module, "DEFAULT_CONFIG", {})

            scrapers.append({
                "name": module_name,
                "scrape": module.scrape,
                "config": config
            })

            logger.info(f"Loaded scraper: {module_name}")

        except Exception as e:
            logger.exception(f"Failed loading scraper {module_name}: {e}")

    return scrapers


# =========================================================
# RUN SINGLE SCRAPER
# =========================================================

def run_scraper(scraper, start_date, end_date):

    name = scraper["name"]
    scrape_func = scraper["scrape"]
    config = scraper["config"]

    try:
        logger.info(f"Running scraper: {name}")

        results = scrape_func(
            start_date,
            end_date,
            **config
        )

        logger.info(f"{name} collected {len(results)} articles")

        return results

    except Exception as e:
        logger.exception(f"{name} failed: {e}")
        return []


# =========================================================
# RUN ALL SCRAPERS
# =========================================================

def run_all_scrapers(start_date, end_date):

    all_results = []

    scrapers = load_scrapers()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:

        futures = {
            executor.submit(
                run_scraper,
                scraper,
                start_date,
                end_date
            ): scraper["name"]
            for scraper in scrapers
        }

        for future in as_completed(futures):

            scraper_name = futures[future]

            try:
                results = future.result()
                all_results.extend(results)

            except Exception as e:
                logger.exception(f"{scraper_name} crashed: {e}")

    return deduplicate_articles(all_results)


# =========================================================
# DEDUPLICATION
# =========================================================

def deduplicate_articles(articles):

    seen = set()
    unique_articles = []

    for article in articles:

        url = article.get("url")

        if not url:
            continue

        if url in seen:
            continue

        seen.add(url)
        unique_articles.append(article)

    return unique_articles


# =========================================================
# MAIN
# =========================================================

def main():

    start_date, skip_enrichment, force_enrichment = parse_arguments()
    end_date = datetime.utcnow()

    logger.info(f"Using start date: {start_date}")

    logger.info("Initializing database...")
    init_db()

    logger.info("Starting scraping pipeline...")

    results = run_all_scrapers(
        start_date,
        end_date
    )

    logger.info(f"Total unique articles: {len(results)}")

    if results:

        logger.info("Saving articles to database...")
        insert_articles(results)

        logger.info("Data saved successfully")

    else:
        logger.warning("No articles collected")

    if not skip_enrichment:
        logger.info("Starting article enrichment...")
        enrich_articles(force=force_enrichment)


if __name__ == "__main__":
    main()

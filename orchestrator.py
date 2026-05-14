import os
import logging
import importlib.util
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

from database.db import init_db, insert_articles
from enrichment import enrich_articles
import argparse

# =========================================================
# CONFIG
# =========================================================

SCRAPER_FOLDERS = [
    "harsh_scrapers",
    "jelena_scrapers",
    "jakub_scrapers",
]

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

    for folder in SCRAPER_FOLDERS:

        if not os.path.isdir(folder):
            logger.warning(f"Scraper folder not found: {folder}")
            continue

        for file in sorted(os.listdir(folder)):

            if not file.endswith(".py"):
                continue

            if file == "__init__.py":
                continue

            module_name = file[:-3]
            scraper_name = f"{folder}/{module_name}"
            scraper_path = os.path.join(folder, file)

            try:
                module = load_scraper_module(
                    folder,
                    module_name,
                    scraper_path
                )

                if not hasattr(module, "scrape"):
                    logger.warning(f"{scraper_name} skipped (missing scrape function)")
                    continue

                config = getattr(module, "DEFAULT_CONFIG", {})

                scrapers.append({
                    "name": scraper_name,
                    "folder": folder,
                    "module": module_name,
                    "scrape": module.scrape,
                    "config": config
                })

                logger.info(f"Loaded scraper: {scraper_name}")

            except Exception as e:
                logger.exception(f"Failed loading scraper {scraper_name}: {e}")

    return scrapers


def load_scraper_module(folder, module_name, scraper_path):
    safe_folder = sanitize_module_part(folder)
    safe_module = sanitize_module_part(module_name)
    import_name = f"dynamic_scrapers.{safe_folder}.{safe_module}"

    spec = importlib.util.spec_from_file_location(
        import_name,
        scraper_path
    )

    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create import spec for {scraper_path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[import_name] = module
    spec.loader.exec_module(module)
    return module


def sanitize_module_part(value):
    return "".join(
        character if character.isalnum() else "_"
        for character in value
    )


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

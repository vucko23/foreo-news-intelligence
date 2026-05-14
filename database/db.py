import sqlite3
import json

DB_NAME = "scraped_data.db"


ARTICLE_COLUMNS = {
    "sentiment_label": "TEXT",
    "sentiment_score": "REAL",
    "sentiment_rationale": "TEXT",
    "business_insights": "TEXT",
    "product_mentions": "TEXT",
    "relevance_score": "REAL",
    "impact_category": "TEXT",
    "impact_rationale": "TEXT",
    "opportunity_score": "REAL",
    "risk_score": "REAL",
    "theme_cluster": "TEXT",
    "article_embedding": "TEXT"
}


def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS articles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT,
        title TEXT,
        url TEXT UNIQUE,
        published_date TEXT,
        author TEXT,
        content TEXT,
        summary TEXT,
        keywords TEXT,
        scraped_at TEXT
    )
    """)

    ensure_article_columns(cursor)

    conn.commit()
    conn.close()


def ensure_article_columns(cursor):
    cursor.execute("PRAGMA table_info(articles)")
    existing_columns = {row[1] for row in cursor.fetchall()}

    for column, column_type in ARTICLE_COLUMNS.items():
        if column not in existing_columns:
            cursor.execute(f"ALTER TABLE articles ADD COLUMN {column} {column_type}")

def insert_articles(articles):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    for article in articles:
        try:
            cursor.execute("""
            INSERT OR IGNORE INTO articles (
                source, title, url, published_date,
                author, content, summary, keywords, scraped_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                article["source"],
                article["title"],
                article["url"],
                article["published_date"],
                article["author"],
                article["content"],
                article["summary"],
                json.dumps(article["keywords"]),
                article["scraped_at"]
            ))
        except Exception as e:
            print("DB Insert Error:", e)

    conn.commit()
    conn.close()

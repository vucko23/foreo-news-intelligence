import json
import logging
import re
import sqlite3
import urllib.error
import urllib.request
from collections import Counter

from database.db import DB_NAME, ensure_article_columns

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_ENRICHMENT_LIMIT = 200

POSITIVE_TERMS = {
    "best", "innovative", "luxury", "effective", "recommended", "award",
    "popular", "premium", "glow", "love", "favorite", "improve", "smooth",
    "clean", "advanced", "benefit", "success", "growth", "strong"
}

NEGATIVE_TERMS = {
    "bad", "problem", "issue", "risk", "recall", "lawsuit", "warning",
    "concern", "complaint", "negative", "decline", "expensive", "damage",
    "critic", "controversy", "fail", "poor", "harm"
}

STOPWORDS = {
    "about", "after", "again", "against", "also", "because", "before",
    "being", "between", "could", "every", "from", "have", "into", "more",
    "most", "other", "over", "some", "than", "that", "their", "there",
    "these", "they", "this", "through", "under", "using", "were", "what",
    "when", "where", "which", "while", "with", "would", "your", "foreo",
    "will", "just", "like", "make", "page", "products", "product"
}


def load_env(path=".env"):
    env = {}

    try:
        with open(path, "r", encoding="utf-8") as env_file:
            for line in env_file:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue

                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass

    return env


def enrich_articles(limit=None, force=False):
    env = load_env()
    model = env.get("OLLAMA_MODEL", "").strip()
    ollama_url = env.get("OLLAMA_URL", DEFAULT_OLLAMA_URL).rstrip("/")
    batch_limit = limit or int(env.get("ENRICHMENT_LIMIT", DEFAULT_ENRICHMENT_LIMIT))

    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    ensure_article_columns(cursor)

    where_clause = ""
    if not force:
        where_clause = """
        WHERE
            summary IS NULL OR summary = ''
            OR keywords IS NULL OR keywords = '' OR keywords = '[]'
            OR sentiment_label IS NULL OR sentiment_label = ''
        """

    rows = cursor.execute(f"""
        SELECT id, source, title, published_date, content, summary, keywords
        FROM articles
        {where_clause}
        ORDER BY published_date DESC
        LIMIT ?
    """, (batch_limit,)).fetchall()

    if not rows:
        logger.info("No articles need enrichment")
        conn.close()
        return 0

    logger.info("Enriching %s articles%s", len(rows), f" with Ollama model {model}" if model else " locally")

    enriched_count = 0
    for row in rows:
        article = dict(row)
        enrichment = enrich_article(article, model=model, ollama_url=ollama_url)

        cursor.execute("""
            UPDATE articles
            SET summary = ?,
                keywords = ?,
                sentiment_label = ?,
                sentiment_score = ?,
                sentiment_rationale = ?,
                business_insights = ?
            WHERE id = ?
        """, (
            enrichment["summary"],
            json.dumps(enrichment["keywords"]),
            enrichment["sentiment_label"],
            enrichment["sentiment_score"],
            enrichment["sentiment_rationale"],
            json.dumps(enrichment["business_insights"]),
            article["id"]
        ))
        enriched_count += 1

    conn.commit()
    conn.close()
    logger.info("Enriched %s articles", enriched_count)
    return enriched_count


def enrich_article(article, model="", ollama_url=DEFAULT_OLLAMA_URL):
    text = article_text(article)

    if model:
        try:
            llm_result = enrich_with_ollama(text, model, ollama_url)
            return normalize_enrichment(llm_result, article)
        except Exception as exc:
            logger.warning("Ollama enrichment failed for article %s: %s", article.get("id"), exc)

    return local_enrichment(article)


def enrich_with_ollama(text, model, ollama_url):
    prompt = f"""
You are a business intelligence analyst for FOREO, a beauty-tech company.
Analyze this news article and return only valid JSON with:
- summary: concise 2 sentence business summary
- keywords: 6 to 10 strategic keywords as strings
- sentiment_label: one of positive, neutral, negative
- sentiment_score: number from -1.0 to 1.0
- sentiment_rationale: one sentence explaining the score
- business_insights: 3 short actionable insights for commercial, PR, or strategy teams

Article:
{text[:9000]}
"""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json"
    }

    request = urllib.request.Request(
        f"{ollama_url}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Ollama at {ollama_url}") from exc

    response_text = data.get("response", "{}")
    return json.loads(response_text)


def normalize_enrichment(result, article):
    fallback = local_enrichment(article)

    keywords = result.get("keywords") or fallback["keywords"]
    if isinstance(keywords, str):
        keywords = [item.strip() for item in keywords.split(",") if item.strip()]

    insights = result.get("business_insights") or fallback["business_insights"]
    if isinstance(insights, str):
        insights = [insights]

    label = str(result.get("sentiment_label") or fallback["sentiment_label"]).lower()
    if label not in {"positive", "neutral", "negative"}:
        label = fallback["sentiment_label"]

    try:
        score = float(result.get("sentiment_score", fallback["sentiment_score"]))
    except (TypeError, ValueError):
        score = fallback["sentiment_score"]

    score = max(-1.0, min(1.0, score))

    return {
        "summary": clean_text(result.get("summary") or fallback["summary"]),
        "keywords": keywords[:10],
        "sentiment_label": label,
        "sentiment_score": score,
        "sentiment_rationale": clean_text(result.get("sentiment_rationale") or fallback["sentiment_rationale"]),
        "business_insights": [clean_text(item) for item in insights[:5]]
    }


def local_enrichment(article):
    text = article_text(article)
    sentences = split_sentences(text)
    summary = " ".join(sentences[:2]) if sentences else article.get("title", "")
    keywords = extract_keywords(text)
    sentiment_label, sentiment_score, rationale = local_sentiment(text)

    insights = [
        f"Track the source '{article.get('source') or 'unknown'}' for follow-up coverage and syndication.",
        "Review product mentions and claims for potential campaign, retail, or PR reuse.",
        "Compare this article with nearby coverage to spot recurring themes and emerging risks."
    ]

    return {
        "summary": clean_text(summary)[:700],
        "keywords": keywords,
        "sentiment_label": sentiment_label,
        "sentiment_score": sentiment_score,
        "sentiment_rationale": rationale,
        "business_insights": insights
    }


def local_sentiment(text):
    words = tokenize(text)
    positive = sum(1 for word in words if word in POSITIVE_TERMS)
    negative = sum(1 for word in words if word in NEGATIVE_TERMS)
    total = positive + negative

    if total == 0:
        return "neutral", 0.0, "No strong positive or negative business signals were detected."

    score = (positive - negative) / total
    if score > 0.15:
        label = "positive"
    elif score < -0.15:
        label = "negative"
    else:
        label = "neutral"

    rationale = f"Detected {positive} positive and {negative} negative signal terms in the article text."
    return label, round(score, 3), rationale


def extract_keywords(text, count=8):
    words = [
        word for word in tokenize(text)
        if len(word) > 3 and word not in STOPWORDS
    ]
    return [word for word, _ in Counter(words).most_common(count)]


def article_text(article):
    parts = [
        article.get("title") or "",
        article.get("summary") or "",
        article.get("content") or ""
    ]
    return clean_text(" ".join(parts))


def clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def split_sentences(text):
    return [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", clean_text(text))
        if sentence.strip()
    ]


def tokenize(text):
    return re.findall(r"[a-zA-Z][a-zA-Z'-]+", text.lower())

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
    "will", "just", "like", "make", "page", "products", "product", "the"
}

PRODUCT_PATTERNS = {
    "LUNA": r"\bluna\b",
    "BEAR": r"\bbear\b",
    "UFO": r"\bufo\b",
    "FAQ": r"\bfaq\b",
    "IRIS": r"\biris\b",
    "ISSA": r"\bissa\b",
    "ESPADA": r"\bespada\b",
    "KIWI": r"\bkiwi\b",
    "FOREO": r"\bforeo\b",
}

THEME_RULES = [
    ("Beauty Tech", {"device", "devices", "tech", "technology", "led", "light", "therapy", "microcurrent"}),
    ("Skincare Routine", {"skin", "skincare", "cleanser", "cleansing", "routine", "facial", "pores", "acne"}),
    ("Retail & Commerce", {"sale", "sales", "discount", "amazon", "price", "deal", "deals", "buy", "shop", "gift"}),
    ("Editorial Recommendations", {"best", "review", "tested", "recommended", "favorite", "guide", "must-have"}),
    ("Brand & PR", {"launch", "brand", "campaign", "award", "celebrity", "trend", "press"}),
    ("Risk & Reputation", NEGATIVE_TERMS),
]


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
    embedding_model = env.get("OLLAMA_EMBEDDING_MODEL", "").strip()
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
            OR product_mentions IS NULL OR product_mentions = ''
            OR relevance_score IS NULL
            OR impact_category IS NULL OR impact_category = ''
            OR opportunity_score IS NULL
            OR risk_score IS NULL
            OR theme_cluster IS NULL OR theme_cluster = ''
            OR (? != '' AND (article_embedding IS NULL OR article_embedding = ''))
        """

    rows = cursor.execute(f"""
        SELECT id, source, title, published_date, content, summary, keywords
        FROM articles
        {where_clause}
        ORDER BY published_date DESC
        LIMIT ?
    """, (embedding_model, batch_limit) if not force else (batch_limit,)).fetchall()

    if not rows:
        logger.info("No articles need enrichment")
        conn.close()
        return 0

    logger.info("Enriching %s articles%s", len(rows), f" with Ollama model {model}" if model else " locally")

    enriched_count = 0
    for row in rows:
        article = dict(row)
        enrichment = enrich_article(article, model=model, ollama_url=ollama_url)
        embedding = None
        if embedding_model:
            try:
                embedding = get_ollama_embedding(
                    enrichment_source_text(article)[:6000],
                    embedding_model,
                    ollama_url
                )
            except Exception as exc:
                logger.warning("Embedding failed for article %s: %s", article.get("id"), exc)

        cursor.execute("""
            UPDATE articles
            SET summary = ?,
                keywords = ?,
                sentiment_label = ?,
                sentiment_score = ?,
                sentiment_rationale = ?,
                business_insights = ?,
                product_mentions = ?,
                relevance_score = ?,
                impact_category = ?,
                impact_rationale = ?,
                opportunity_score = ?,
                risk_score = ?,
                theme_cluster = ?,
                article_embedding = COALESCE(?, article_embedding)
            WHERE id = ?
        """, (
            enrichment["summary"],
            json.dumps(enrichment["keywords"]),
            enrichment["sentiment_label"],
            enrichment["sentiment_score"],
            enrichment["sentiment_rationale"],
            json.dumps(enrichment["business_insights"]),
            json.dumps(enrichment["product_mentions"]),
            enrichment["relevance_score"],
            enrichment["impact_category"],
            enrichment["impact_rationale"],
            enrichment["opportunity_score"],
            enrichment["risk_score"],
            enrichment["theme_cluster"],
            json.dumps(embedding) if embedding else None,
            article["id"]
        ))
        enriched_count += 1

    conn.commit()
    conn.close()
    logger.info("Enriched %s articles", enriched_count)
    return enriched_count


def enrich_article(article, model="", ollama_url=DEFAULT_OLLAMA_URL):
    text = enrichment_source_text(article)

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
- product_mentions: FOREO products mentioned, as an array
- relevance_score: number from 0.0 to 1.0 for how much the article is about FOREO
- impact_category: one of PR opportunity, sales opportunity, brand risk, competitor signal, market trend, low relevance
- impact_rationale: one sentence explaining the category
- opportunity_score: number from 0.0 to 1.0
- risk_score: number from 0.0 to 1.0
- theme_cluster: short theme label

Article:
{text[:9000]}
"""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json"
    }

    try:
        data = post_ollama_json(ollama_url, "generate", payload)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Ollama at {ollama_url}") from exc

    response_text = data.get("response", "{}")
    return json.loads(response_text)


def get_ollama_embedding(text, model, ollama_url):
    payload = {
        "model": model,
        "prompt": text
    }
    data = post_ollama_json(ollama_url, "embeddings", payload)

    embedding = data.get("embedding") or []
    return embedding if isinstance(embedding, list) else []


def post_ollama_json(ollama_url, endpoint, payload):
    request = urllib.request.Request(
        ollama_endpoint(ollama_url, endpoint),
        data=json.dumps(payload).encode("utf-8"),
        headers=ollama_headers()
    )

    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def ollama_headers():
    headers = {"Content-Type": "application/json"}
    api_key = load_env().get("OLLAMA_API_KEY", "").strip()

    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    return headers


def ollama_endpoint(ollama_url, endpoint):
    base_url = ollama_url.rstrip("/")
    if base_url.endswith("/api"):
        return f"{base_url}/{endpoint}"
    return f"{base_url}/api/{endpoint}"


def normalize_enrichment(result, article):
    fallback = local_enrichment(article)

    keywords = result.get("keywords") or fallback["keywords"]
    if isinstance(keywords, str):
        keywords = [item.strip() for item in keywords.split(",") if item.strip()]

    insights = result.get("business_insights") or fallback["business_insights"]
    if isinstance(insights, str):
        insights = [insights]

    products = result.get("product_mentions") or fallback["product_mentions"]
    if isinstance(products, str):
        products = [item.strip() for item in products.split(",") if item.strip()]

    label = str(result.get("sentiment_label") or fallback["sentiment_label"]).lower()
    if label not in {"positive", "neutral", "negative"}:
        label = fallback["sentiment_label"]

    try:
        score = float(result.get("sentiment_score", fallback["sentiment_score"]))
    except (TypeError, ValueError):
        score = fallback["sentiment_score"]

    score = max(-1.0, min(1.0, score))

    relevance_score = bounded_float(
        result.get("relevance_score"),
        fallback["relevance_score"],
        0.0,
        1.0
    )
    opportunity_score = bounded_float(
        result.get("opportunity_score"),
        fallback["opportunity_score"],
        0.0,
        1.0
    )
    risk_score = bounded_float(
        result.get("risk_score"),
        fallback["risk_score"],
        0.0,
        1.0
    )

    return {
        "summary": clean_text(result.get("summary") or fallback["summary"]),
        "keywords": keywords[:10],
        "sentiment_label": label,
        "sentiment_score": score,
        "sentiment_rationale": clean_text(result.get("sentiment_rationale") or fallback["sentiment_rationale"]),
        "business_insights": [clean_text(item) for item in insights[:5]],
        "product_mentions": normalize_products(products),
        "relevance_score": relevance_score,
        "impact_category": normalize_impact_category(result.get("impact_category") or fallback["impact_category"]),
        "impact_rationale": clean_text(result.get("impact_rationale") or fallback["impact_rationale"]),
        "opportunity_score": opportunity_score,
        "risk_score": risk_score,
        "theme_cluster": clean_text(result.get("theme_cluster") or fallback["theme_cluster"])
    }


def local_enrichment(article):
    text = enrichment_source_text(article)
    sentences = split_sentences(text)
    summary = " ".join(sentences[:2]) if sentences else article.get("title", "")
    keywords = extract_keywords(text)
    sentiment_label, sentiment_score, rationale = local_sentiment(text)
    products = detect_product_mentions(text)
    relevance_score = score_relevance(text, products)
    theme_cluster = detect_theme_cluster(text, keywords)
    impact_category, impact_rationale = classify_impact(
        text,
        sentiment_label,
        sentiment_score,
        products,
        relevance_score,
        theme_cluster
    )
    opportunity_score = score_opportunity(sentiment_score, relevance_score, products, text)
    risk_score = score_risk(sentiment_score, relevance_score, text)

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
        "business_insights": insights,
        "product_mentions": products,
        "relevance_score": relevance_score,
        "impact_category": impact_category,
        "impact_rationale": impact_rationale,
        "opportunity_score": opportunity_score,
        "risk_score": risk_score,
        "theme_cluster": theme_cluster
    }


def detect_product_mentions(text):
    mentions = []
    for product, pattern in PRODUCT_PATTERNS.items():
        if re.search(pattern, text, flags=re.IGNORECASE):
            mentions.append(product)
    return mentions


def normalize_products(products):
    known = {product.lower(): product for product in PRODUCT_PATTERNS}
    normalized = []
    for product in products:
        product_key = clean_text(product).lower()
        product_name = known.get(product_key, clean_text(product).upper())
        if product_name and product_name not in normalized:
            normalized.append(product_name)
    return normalized[:10]


def score_relevance(text, products):
    lowered = text.lower()
    foreo_count = lowered.count("foreo")
    title_bonus = 0.2 if "foreo" in lowered[:250] else 0.0
    product_bonus = min(0.35, len([product for product in products if product != "FOREO"]) * 0.12)
    mention_score = min(0.45, foreo_count * 0.08)
    content_bonus = 0.15 if foreo_count >= 2 and len(text) > 800 else 0.0
    return round(min(1.0, title_bonus + product_bonus + mention_score + content_bonus), 3)


def detect_theme_cluster(text, keywords):
    words = set(tokenize(text)) | {keyword.lower() for keyword in keywords}
    best_theme = "General Coverage"
    best_score = 0

    for theme, terms in THEME_RULES:
        score = len(words & terms)
        if score > best_score:
            best_theme = theme
            best_score = score

    return best_theme


def classify_impact(text, sentiment_label, sentiment_score, products, relevance_score, theme_cluster):
    lowered = text.lower()

    if relevance_score < 0.2:
        return "low relevance", "FOREO appears only lightly or indirectly in this article."

    if sentiment_label == "negative" or score_risk(sentiment_score, relevance_score, text) >= 0.55:
        return "brand risk", "The article contains negative or reputational risk signals."

    commerce_terms = {"sale", "discount", "deal", "price", "buy", "shop", "amazon", "gift", "best"}
    if any(term in lowered for term in commerce_terms):
        return "sales opportunity", "The article contains retail, buying-intent, or recommendation signals."

    if products and sentiment_score >= 0.2:
        return "PR opportunity", "The article mentions FOREO products with positive or reusable messaging."

    if theme_cluster in {"Beauty Tech", "Skincare Routine"}:
        return "market trend", "The article reflects a broader beauty or skincare trend relevant to FOREO."

    return "market trend", "The article may help track category conversation and market context."


def normalize_impact_category(value):
    valid = {
        "PR opportunity",
        "sales opportunity",
        "brand risk",
        "competitor signal",
        "market trend",
        "low relevance"
    }
    cleaned = clean_text(value)
    for category in valid:
        if cleaned.lower() == category.lower():
            return category
    return "market trend"


def score_opportunity(sentiment_score, relevance_score, products, text):
    if relevance_score < 0.2:
        return round(min(0.2, max(0.0, sentiment_score) * 0.15), 3)

    lowered = text.lower()
    commerce_bonus = 0.15 if any(term in lowered for term in ("best", "buy", "deal", "gift", "recommended")) else 0.0
    product_bonus = min(0.2, len([product for product in products if product != "FOREO"]) * 0.06)
    sentiment_bonus = max(0.0, sentiment_score) * 0.35
    return round(min(1.0, relevance_score * 0.45 + sentiment_bonus + commerce_bonus + product_bonus), 3)


def score_risk(sentiment_score, relevance_score, text):
    if relevance_score < 0.2 and sentiment_score >= 0:
        return 0.0

    lowered = text.lower()
    risk_terms = sum(1 for term in NEGATIVE_TERMS if term in lowered)
    sentiment_risk = abs(min(0.0, sentiment_score)) * 0.45
    term_risk = min(0.35, risk_terms * 0.08)
    return round(min(1.0, relevance_score * 0.2 + sentiment_risk + term_risk), 3)


def bounded_float(value, fallback, minimum, maximum):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        numeric = fallback
    return round(max(minimum, min(maximum, numeric)), 3)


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


def enrichment_source_text(article):
    parts = [
        article.get("title") or "",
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

import json
import logging
import re
import sqlite3
import urllib.error
import urllib.request

from database.db import DB_NAME, ensure_article_columns


logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_ENRICHMENT_LIMIT = 200


# --------------------------------------------------
# ENV LOADING
# --------------------------------------------------

def load_env(path=".env"):
    env = {}

    try:
        with open(path, "r", encoding="utf-8") as env_file:
            for line in env_file:
                line = line.strip()

                if not line or line.startswith("#") or "=" not in line:
                    continue

                key, value = line.split("=", 1)

                env[key.strip()] = (
                    value.strip()
                    .strip('"')
                    .strip("'")
                )

    except FileNotFoundError:
        pass

    return env


# --------------------------------------------------
# MAIN ENTRY POINT
# KEEP SIGNATURE SAME
# --------------------------------------------------

def enrich_articles(limit=None, force=False):

    env = load_env()

    model = env.get(
        "OLLAMA_MODEL",
        ""
    ).strip()

    embedding_model = env.get(
        "OLLAMA_EMBEDDING_MODEL",
        ""
    ).strip()


    ollama_url = env.get(
        "OLLAMA_URL",
        DEFAULT_OLLAMA_URL
    ).rstrip("/")


    batch_limit = limit or int(
        env.get(
            "ENRICHMENT_LIMIT",
            DEFAULT_ENRICHMENT_LIMIT
        )
    )


    if not model:
        raise RuntimeError(
            "OLLAMA_MODEL is required for AI enrichment"
        )


    conn = sqlite3.connect(DB_NAME)

    conn.row_factory = sqlite3.Row

    cursor = conn.cursor()


    ensure_article_columns(cursor)


    where_clause = ""


    if not force:

        where_clause = """
        WHERE
            summary IS NULL OR summary = ''
            OR keywords IS NULL OR keywords = ''
            OR sentiment_label IS NULL OR sentiment_label = ''
            OR product_mentions IS NULL OR product_mentions = ''
            OR relevance_score IS NULL
            OR impact_category IS NULL OR impact_category = ''
            OR opportunity_score IS NULL
            OR risk_score IS NULL
            OR theme_cluster IS NULL OR theme_cluster = ''
        """



    rows = cursor.execute(
        f"""
        SELECT
            id,
            source,
            title,
            published_date,
            content,
            summary,
            keywords

        FROM articles

        {where_clause}

        ORDER BY published_date DESC

        LIMIT ?
        """,

        (batch_limit,)
    ).fetchall()



    if not rows:

        logger.info(
            "No articles require enrichment"
        )

        conn.close()

        return 0



    logger.info(
        "AI enriching %s articles using %s",
        len(rows),
        model
    )



    count = 0



    for row in rows:


        article = dict(row)


        try:

            enrichment = enrich_article(
                article,
                model,
                ollama_url
            )


        except Exception as exc:

            logger.exception(
                "Failed article %s : %s",
                article["id"],
                exc
            )

            continue



        embedding = None


        if embedding_model:

            try:

                embedding = get_ollama_embedding(
                    enrichment_source_text(article)[:6000],
                    embedding_model,
                    ollama_url
                )

            except Exception as exc:

                logger.warning(
                    "Embedding failed: %s",
                    exc
                )



        cursor.execute(
            """
            UPDATE articles

            SET

                summary=?,
                keywords=?,

                sentiment_label=?,
                sentiment_score=?,
                sentiment_rationale=?,

                business_insights=?,

                product_mentions=?,

                relevance_score=?,

                impact_category=?,
                impact_rationale=?,

                opportunity_score=?,
                risk_score=?,

                theme_cluster=?,

                article_embedding =
                    COALESCE(
                        ?,
                        article_embedding
                    )

            WHERE id=?
            """,

            (

                enrichment["summary"],

                json.dumps(
                    enrichment["keywords"]
                ),

                enrichment["sentiment_label"],

                enrichment["sentiment_score"],

                enrichment["sentiment_rationale"],

                json.dumps(
                    enrichment["business_insights"]
                ),

                json.dumps(
                    enrichment["product_mentions"]
                ),

                enrichment["relevance_score"],

                enrichment["impact_category"],

                enrichment["impact_rationale"],

                enrichment["opportunity_score"],

                enrichment["risk_score"],

                enrichment["theme_cluster"],


                json.dumps(embedding)
                if embedding else None,


                article["id"]
            )
        )


        count += 1



    conn.commit()

    conn.close()


    logger.info(
        "AI enriched %s articles",
        count
    )


    return count



# --------------------------------------------------
# ARTICLE ANALYSIS
# --------------------------------------------------


def enrich_article(
        article,
        model="",
        ollama_url=DEFAULT_OLLAMA_URL
):


    text = enrichment_source_text(article)


    result = enrich_with_ollama(
        text,
        model,
        ollama_url
    )


    return normalize_ai_response(
        result
    )



def enrich_with_ollama(
        text,
        model,
        ollama_url
):


    prompt = f"""
You are an expert business intelligence analyst for FOREO.

Analyze this article like a human strategist.

Do NOT use keyword counting.

Understand:
- brand importance
- sentiment
- reputation impact
- PR potential
- sales opportunity
- competitor signals
- market trends


Return ONLY JSON.

Schema:

{{
"summary":"",
"keywords":[],

"sentiment_label":
"positive|neutral|negative",

"sentiment_score":0,

"sentiment_rationale":"",

"business_insights":[],

"product_mentions":[],

"competitor_mentions":[],

"market_trends":[],

"relevance_score":0,

"impact_category":
"PR opportunity|sales opportunity|brand risk|competitor signal|market trend|low relevance",

"impact_rationale":"",

"opportunity_score":0,

"risk_score":0,

"theme_cluster":"",

"analysis_confidence":0
}}


Scoring:
0 = none
1 = extremely strong


Article:

{text[:12000]}
"""


    payload = {

        "model": model,

        "prompt": prompt,

        "stream": False,

        "format": "json",

        "options": {

            "temperature": 0.2

        }

    }



    data = post_ollama_json(
        ollama_url,
        "generate",
        payload
    )


    return safe_json_parse(
        data.get(
            "response",
            "{}"
        )
    )

# --------------------------------------------------
# NORMALIZATION
# --------------------------------------------------

def normalize_ai_response(result):

    return {

        "summary":
            clean_text(
                result.get(
                    "summary",
                    ""
                )
            )[:1000],


        "keywords":
            ensure_list(
                result.get(
                    "keywords",
                    []
                )
            )[:10],



        "sentiment_label":
            normalize_sentiment(
                result.get(
                    "sentiment_label"
                )
            ),



        "sentiment_score":
            bounded_float(
                result.get(
                    "sentiment_score"
                ),
                0,
                -1,
                1
            ),



        "sentiment_rationale":
            clean_text(
                result.get(
                    "sentiment_rationale",
                    ""
                )
            ),



        "business_insights":
            ensure_list(
                result.get(
                    "business_insights",
                    []
                )
            )[:5],



        "product_mentions":
            ensure_list(
                result.get(
                    "product_mentions",
                    []
                )
            )[:20],



        "relevance_score":
            bounded_float(
                result.get(
                    "relevance_score"
                ),
                0,
                0,
                1
            ),



        "impact_category":
            normalize_impact_category(
                result.get(
                    "impact_category"
                )
            ),



        "impact_rationale":
            clean_text(
                result.get(
                    "impact_rationale",
                    ""
                )
            ),



        "opportunity_score":
            bounded_float(
                result.get(
                    "opportunity_score"
                ),
                0,
                0,
                1
            ),



        "risk_score":
            bounded_float(
                result.get(
                    "risk_score"
                ),
                0,
                0,
                1
            ),



        "theme_cluster":
            clean_text(
                result.get(
                    "theme_cluster",
                    "General"
                )
            )
    }




def normalize_sentiment(value):

    value = clean_text(value).lower()

    if value in {
        "positive",
        "negative",
        "neutral"
    }:
        return value


    return "neutral"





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


    for item in valid:

        if cleaned.lower() == item.lower():

            return item


    return "market trend"





# --------------------------------------------------
# OLLAMA HELPERS
# --------------------------------------------------


def get_ollama_embedding(
        text,
        model,
        ollama_url
):


    payload = {

        "model": model,

        "prompt": text

    }



    data = post_ollama_json(

        ollama_url,

        "embeddings",

        payload

    )



    embedding = data.get(
        "embedding",
        []
    )


    return (
        embedding
        if isinstance(
            embedding,
            list
        )
        else []
    )




def post_ollama_json(
        ollama_url,
        endpoint,
        payload
):


    request = urllib.request.Request(

        ollama_endpoint(
            ollama_url,
            endpoint
        ),


        data=json.dumps(
            payload
        ).encode(
            "utf-8"
        ),


        headers=ollama_headers()

    )



    with urllib.request.urlopen(
            request,
            timeout=180
    ) as response:


        return json.loads(

            response.read()
            .decode("utf-8")

        )





def ollama_endpoint(
        ollama_url,
        endpoint
):

    base = ollama_url.rstrip("/")


    if base.endswith(
        "/api"
    ):

        return (
            f"{base}/{endpoint}"
        )


    return (
        f"{base}/api/{endpoint}"
    )





def ollama_headers():

    headers = {

        "Content-Type":
            "application/json"

    }


    api_key = (
        load_env()
        .get(
            "OLLAMA_API_KEY",
            ""
        )
        .strip()
    )


    if api_key:

        headers[
            "Authorization"
        ] = (
            f"Bearer {api_key}"
        )


    return headers




# --------------------------------------------------
# SAFETY HELPERS
# --------------------------------------------------


def safe_json_parse(text):


    try:

        return json.loads(text)


    except Exception:


        match = re.search(

            r"\{.*\}",

            text,

            flags=re.S

        )


        if match:

            try:

                return json.loads(
                    match.group(0)
                )

            except Exception:

                pass


    return {}





def bounded_float(
        value,
        fallback,
        minimum,
        maximum
):

    try:

        value = float(value)


    except Exception:

        value = fallback



    return round(

        max(
            minimum,
            min(
                maximum,
                value
            )
        ),

        3

    )





def ensure_list(value):


    if isinstance(
        value,
        list
    ):

        return [
            clean_text(x)
            for x in value
            if clean_text(x)
        ]



    if isinstance(
        value,
        str
    ):


        return [

            x.strip()

            for x in value.split(",")

            if x.strip()

        ]


    return []





# --------------------------------------------------
# TEXT HELPERS
# --------------------------------------------------


def enrichment_source_text(article):


    return clean_text(

        " ".join(

            [

                article.get(
                    "title"
                )
                or "",


                article.get(
                    "content"
                )
                or ""

            ]

        )

    )





def article_text(article):

    return clean_text(

        " ".join(

            [

                article.get(
                    "title"
                )
                or "",


                article.get(
                    "summary"
                )
                or "",


                article.get(
                    "content"
                )
                or ""

            ]

        )

    )





def clean_text(value):


    return re.sub(

        r"\s+",

        " ",

        str(
            value or ""
        )

    ).strip()

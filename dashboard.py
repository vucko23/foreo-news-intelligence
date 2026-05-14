import argparse
import json
import sqlite3
import subprocess
import sys
import re
from collections import Counter
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from database.db import DB_NAME, init_db
from enrichment import DEFAULT_OLLAMA_URL, article_text, get_ollama_embedding, load_env

ROOT = Path(__file__).parent
DB_PATH = ROOT / DB_NAME


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/":
            self.send_html(HTML)
            return

        if parsed.path == "/api/overview":
            self.send_json(get_overview(parse_qs(parsed.query)))
            return

        if parsed.path == "/api/articles":
            self.send_json(get_articles(parse_qs(parsed.query)))
            return

        if parsed.path == "/api/sources":
            self.send_json(get_sources(parse_qs(parsed.query)))
            return

        if parsed.path == "/api/intelligence":
            self.send_json(get_intelligence(parse_qs(parsed.query)))
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self.read_json()

        if parsed.path == "/api/ask":
            self.send_json(answer_question(body))
            return

        if parsed.path == "/api/refresh":
            self.send_json(run_orchestrator(body))
            return

        self.send_error(404)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length == 0:
            return {}
        raw_body = self.rfile.read(length).decode("utf-8")
        return json.loads(raw_body or "{}")

    def send_json(self, data, status=200):
        payload = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def send_html(self, html):
        payload = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def connect():
    init_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def first_value(query, key, default=""):
    value = query.get(key, [default])[0]
    return value or default


def start_date_clause(query, alias=""):
    start_date = first_value(query, "start_date")
    prefix = f"{alias}." if alias else ""
    if start_date:
        return f"WHERE date({prefix}published_date) >= date(?)", [start_date]
    return "", []


def get_overview(query):
    conn = connect()
    where_clause, params = start_date_clause(query)

    totals = conn.execute(f"""
        SELECT
            COUNT(*) AS article_count,
            COUNT(DISTINCT source) AS source_count,
            MIN(date(published_date)) AS min_date,
            MAX(date(published_date)) AS max_date,
            AVG(COALESCE(sentiment_score, 0)) AS avg_sentiment
        FROM articles
        {where_clause}
    """, params).fetchone()

    sentiments = rows_to_dicts(conn.execute(f"""
        SELECT COALESCE(sentiment_label, 'unscored') AS label, COUNT(*) AS count
        FROM articles
        {where_clause}
        GROUP BY COALESCE(sentiment_label, 'unscored')
    """, params).fetchall())

    sources = rows_to_dicts(conn.execute(f"""
        SELECT source, COUNT(*) AS count, AVG(COALESCE(sentiment_score, 0)) AS avg_sentiment
        FROM articles
        {where_clause}
        GROUP BY source
        ORDER BY count DESC
        LIMIT 12
    """, params).fetchall())

    timeline = rows_to_dicts(conn.execute(f"""
        SELECT date(published_date) AS date, COUNT(*) AS count, AVG(COALESCE(sentiment_score, 0)) AS avg_sentiment
        FROM articles
        {where_clause}
        GROUP BY date(published_date)
        ORDER BY date(published_date)
    """, params).fetchall())

    keyword_counter = {}
    keyword_rows = conn.execute(f"SELECT keywords FROM articles {where_clause}", params).fetchall()
    for row in keyword_rows:
        for keyword in parse_json_list(row["keywords"]):
            keyword_counter[keyword] = keyword_counter.get(keyword, 0) + 1

    conn.close()

    return {
        "totals": dict(totals),
        "sentiments": sentiments,
        "sources": sources,
        "timeline": timeline,
        "keywords": [
            {"keyword": keyword, "count": count}
            for keyword, count in sorted(keyword_counter.items(), key=lambda item: item[1], reverse=True)[:18]
        ]
    }


def get_articles(query):
    conn = connect()
    params = []
    clauses = []

    start_date = first_value(query, "start_date")
    search = first_value(query, "q").strip()
    sentiment = first_value(query, "sentiment")
    source = first_value(query, "source")

    if start_date:
        clauses.append("date(published_date) >= date(?)")
        params.append(start_date)
    if search:
        clauses.append("(title LIKE ? OR content LIKE ? OR summary LIKE ? OR keywords LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like, like])
    if sentiment:
        clauses.append("sentiment_label = ?")
        params.append(sentiment)
    if source:
        clauses.append("source = ?")
        params.append(source)

    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = rows_to_dicts(conn.execute(f"""
        SELECT id, source, title, url, published_date, author, summary, keywords,
               sentiment_label, sentiment_score, sentiment_rationale, business_insights,
               product_mentions, relevance_score, impact_category, impact_rationale,
               opportunity_score, risk_score, theme_cluster
        FROM articles
        {where_clause}
        ORDER BY date(published_date) DESC, id DESC
        LIMIT 100
    """, params).fetchall())

    for row in rows:
        row["keywords"] = parse_json_list(row.get("keywords"))
        row["business_insights"] = parse_json_list(row.get("business_insights"))
        row["product_mentions"] = parse_json_list(row.get("product_mentions"))

    conn.close()
    return {"articles": rows}


def get_sources(query):
    conn = connect()
    where_clause, params = start_date_clause(query)

    rows = rows_to_dicts(conn.execute(f"""
        SELECT source, COUNT(*) AS count, AVG(COALESCE(sentiment_score, 0)) AS avg_sentiment
        FROM articles
        {where_clause}
        GROUP BY source
        ORDER BY source COLLATE NOCASE
    """, params).fetchall())

    conn.close()
    return {"sources": rows}


def get_intelligence(query):
    conn = connect()
    where_clause, params = start_date_clause(query)

    rows = rows_to_dicts(conn.execute(f"""
        SELECT id, source, title, url, published_date, summary, keywords,
               sentiment_label, sentiment_score, product_mentions,
               relevance_score, impact_category, opportunity_score,
               risk_score, theme_cluster, business_insights
        FROM articles
        {where_clause}
        ORDER BY date(published_date) DESC, id DESC
    """, params).fetchall())
    conn.close()

    for row in rows:
        row["keywords"] = parse_json_list(row.get("keywords"))
        row["product_mentions"] = parse_json_list(row.get("product_mentions"))
        row["business_insights"] = parse_json_list(row.get("business_insights"))
        row["sentiment_score"] = row.get("sentiment_score") or 0
        row["relevance_score"] = row.get("relevance_score") or 0
        row["opportunity_score"] = row.get("opportunity_score") or 0
        row["risk_score"] = row.get("risk_score") or 0

    products = aggregate_products(rows)
    themes = aggregate_field(rows, "theme_cluster")
    impacts = aggregate_field(rows, "impact_category")
    source_value = aggregate_source_value(rows)

    opportunities = sorted(
        [
            row for row in rows
            if row["opportunity_score"] >= 0.35
            and row["relevance_score"] >= 0.2
            and row.get("impact_category") != "low relevance"
        ],
        key=lambda row: (row["opportunity_score"], row["relevance_score"]),
        reverse=True
    )[:8]
    risks = sorted(
        [
            row for row in rows
            if row.get("impact_category") == "brand risk"
            or (row["risk_score"] >= 0.25 and row["relevance_score"] >= 0.2)
        ],
        key=lambda row: (row["risk_score"], row["relevance_score"]),
        reverse=True
    )[:8]

    return {
        "products": products,
        "themes": themes,
        "impacts": impacts,
        "source_value": source_value,
        "opportunities": slim_articles(opportunities),
        "risks": slim_articles(risks),
        "brief": build_executive_brief(rows, opportunities, risks, products, themes)
    }


def answer_question(body):
    question = (body.get("question") or "").strip()
    start_date = body.get("start_date") or ""

    if not question:
        return {"answer": "Ask a question about the article database first.", "sources": []}

    conn = connect()
    params = []
    clauses = []

    if start_date:
        clauses.append("date(published_date) >= date(?)")
        params.append(start_date)

    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = rows_to_dicts(conn.execute(f"""
        SELECT id, source, title, url, published_date, content, summary,
               keywords, sentiment_label, sentiment_score, product_mentions,
               relevance_score, impact_category, opportunity_score, risk_score,
               theme_cluster, article_embedding
        FROM articles
        {where_clause}
        ORDER BY date(published_date) DESC
        LIMIT 250
    """, params).fetchall())

    if not rows:
        rows = rows_to_dicts(conn.execute("""
            SELECT id, source, title, url, published_date, content, summary,
                   keywords, sentiment_label, sentiment_score, product_mentions,
                   relevance_score, impact_category, opportunity_score, risk_score,
                   theme_cluster, article_embedding
            FROM articles
            ORDER BY date(published_date) DESC
            LIMIT 250
        """).fetchall())

    conn.close()
    env = load_env()
    rows = rank_articles_for_question(question, rows, env)[:8]

    model = env.get("OLLAMA_MODEL", "").strip()
    if model:
        answer = ask_ollama(question, rows, model, env.get("OLLAMA_URL", DEFAULT_OLLAMA_URL).rstrip("/"))
    else:
        answer = local_answer(question, rows)

    return {
        "answer": answer,
        "sources": [
            {
                "title": row["title"],
                "source": row["source"],
                "url": row["url"],
                "published_date": row["published_date"],
                "sentiment_label": row["sentiment_label"],
                "sentiment_score": row["sentiment_score"]
            }
            for row in rows[:5]
        ]
    }


def ask_ollama(question, rows, model, ollama_url):
    import urllib.request

    context = "\n\n".join(
        f"Source {index + 1}: {row['title']} ({row['source']}, {row['published_date']})\n"
        f"Summary: {row.get('summary') or ''}\n"
        f"Excerpt: {article_text(row)[:1400]}"
        for index, row in enumerate(rows)
    )
    prompt = f"""
Use only the article context below to answer the business question.
Be concise, call out uncertainty, and include actionable implications.

Question: {question}

Article context:
{context}
"""
    payload = {"model": model, "prompt": prompt, "stream": False}
    request = urllib.request.Request(
        f"{ollama_url}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8")).get("response", "").strip()


def local_answer(question, rows):
    if not rows:
        return "I could not find matching articles in the current database."

    themes = []
    for row in rows[:5]:
        summary = row.get("summary") or "No summary is available yet."
        themes.append(f"- {row['title']} ({row['source']}): {summary}")

    return (
        "Ollama is not configured, so this is a semantic retrieval summary rather than a generated answer.\n"
        + "\n".join(themes)
    )


def aggregate_products(rows):
    products = {}
    for row in rows:
        for product in row["product_mentions"]:
            current = products.setdefault(product, {
                "product": product,
                "count": 0,
                "avg_sentiment": 0,
                "avg_relevance": 0,
                "opportunity": 0,
                "risk": 0
            })
            current["count"] += 1
            current["avg_sentiment"] += row["sentiment_score"]
            current["avg_relevance"] += row["relevance_score"]
            current["opportunity"] += row["opportunity_score"]
            current["risk"] += row["risk_score"]

    for product in products.values():
        count = max(1, product["count"])
        product["avg_sentiment"] = round(product["avg_sentiment"] / count, 3)
        product["avg_relevance"] = round(product["avg_relevance"] / count, 3)
        product["opportunity"] = round(product["opportunity"] / count, 3)
        product["risk"] = round(product["risk"] / count, 3)

    return sorted(products.values(), key=lambda item: item["count"], reverse=True)


def aggregate_field(rows, field):
    counter = Counter(row.get(field) or "Unclassified" for row in rows)
    return [
        {"label": label, "count": count}
        for label, count in counter.most_common(12)
    ]


def aggregate_source_value(rows):
    sources = {}
    for row in rows:
        current = sources.setdefault(row["source"], {
            "source": row["source"],
            "count": 0,
            "avg_sentiment": 0,
            "avg_relevance": 0,
            "avg_opportunity": 0,
            "avg_risk": 0,
            "value_score": 0
        })
        current["count"] += 1
        current["avg_sentiment"] += row["sentiment_score"]
        current["avg_relevance"] += row["relevance_score"]
        current["avg_opportunity"] += row["opportunity_score"]
        current["avg_risk"] += row["risk_score"]

    for source in sources.values():
        count = max(1, source["count"])
        source["avg_sentiment"] = round(source["avg_sentiment"] / count, 3)
        source["avg_relevance"] = round(source["avg_relevance"] / count, 3)
        source["avg_opportunity"] = round(source["avg_opportunity"] / count, 3)
        source["avg_risk"] = round(source["avg_risk"] / count, 3)
        source["value_score"] = round(
            min(1.0, source["avg_relevance"] * 0.45 + source["avg_opportunity"] * 0.4 + min(0.15, source["count"] / 100)),
            3
        )

    return sorted(sources.values(), key=lambda item: item["value_score"], reverse=True)[:12]


def slim_articles(rows):
    return [
        {
            "id": row["id"],
            "source": row["source"],
            "title": row["title"],
            "url": row["url"],
            "published_date": row["published_date"],
            "summary": row.get("summary"),
            "sentiment_label": row.get("sentiment_label"),
            "sentiment_score": row.get("sentiment_score"),
            "relevance_score": row.get("relevance_score"),
            "opportunity_score": row.get("opportunity_score"),
            "risk_score": row.get("risk_score"),
            "impact_category": row.get("impact_category"),
            "theme_cluster": row.get("theme_cluster"),
            "product_mentions": row.get("product_mentions", []),
            "business_insights": row.get("business_insights", [])
        }
        for row in rows
    ]


def build_executive_brief(rows, opportunities, risks, products, themes):
    total = len(rows)
    if total == 0:
        return {
            "headline": "No matching coverage found for the selected date range.",
            "bullets": [],
            "actions": []
        }

    positive = sum(1 for row in rows if row.get("sentiment_label") == "positive")
    top_product = products[0]["product"] if products else "FOREO"
    top_theme = themes[0]["label"] if themes else "General Coverage"

    bullets = [
        f"{total} articles match the selected period, with {positive} positive articles.",
        f"Top tracked product signal: {top_product}.",
        f"Dominant coverage theme: {top_theme}.",
    ]

    if opportunities:
        bullets.append(f"Strongest opportunity: {opportunities[0]['title']} from {opportunities[0]['source']}.")
    if risks:
        bullets.append(f"Highest risk item: {risks[0]['title']} from {risks[0]['source']}.")

    actions = [
        "Prioritize high-opportunity articles for PR amplification and retailer support.",
        "Review high-risk articles for claim, pricing, or reputation follow-up.",
        "Compare product mentions against active campaigns to see where coverage is underdeveloped."
    ]

    return {
        "headline": f"{top_theme} is the leading coverage pattern, with {top_product} as the strongest product signal.",
        "bullets": bullets,
        "actions": actions
    }


def rank_articles_for_question(question, rows, env=None):
    query_terms = set(tokenize(question))
    query_embedding = []
    env = env or {}
    embedding_model = env.get("OLLAMA_EMBEDDING_MODEL", "").strip()
    if embedding_model:
        try:
            query_embedding = get_ollama_embedding(
                question,
                embedding_model,
                env.get("OLLAMA_URL", DEFAULT_OLLAMA_URL).rstrip("/")
            )
        except Exception:
            query_embedding = []

    for row in rows:
        searchable = " ".join([
            row.get("title") or "",
            row.get("summary") or "",
            row.get("content") or "",
            row.get("keywords") or "",
            row.get("product_mentions") or "",
            row.get("impact_category") or "",
            row.get("theme_cluster") or ""
        ])
        text_terms = set(tokenize(searchable))
        overlap = len(query_terms & text_terms)
        row_embedding = parse_json_list(row.get("article_embedding"))
        embedding_score = cosine_similarity(query_embedding, row_embedding) if query_embedding and row_embedding else 0
        row["_rank"] = (
            embedding_score * 0.55
            + overlap * 0.25
            + (row.get("relevance_score") or 0) * 0.1
            + abs(row.get("sentiment_score") or 0) * 0.1
            + (row.get("opportunity_score") or 0) * 0.05
            + (row.get("risk_score") or 0) * 0.05
        )

    return sorted(rows, key=lambda row: row["_rank"], reverse=True)


def tokenize(value):
    return [
        token for token in re.findall(r"[a-zA-Z][a-zA-Z'-]+", str(value).lower())
        if len(token) > 2
    ]


def cosine_similarity(left, right):
    if not left or not right or len(left) != len(right):
        return 0

    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5

    if left_norm == 0 or right_norm == 0:
        return 0

    return dot / (left_norm * right_norm)


def run_orchestrator(body):
    start_date = body.get("start_date") or ""
    command = [sys.executable, str(ROOT / "orchestrator.py")]

    if start_date:
        parsed = datetime.strptime(start_date, "%Y-%m-%d")
        command.extend([str(parsed.year), str(parsed.month), str(parsed.day)])

    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=1800
    )

    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": completed.stdout[-5000:],
        "stderr": completed.stderr[-5000:]
    }


def parse_json_list(value):
    if not value:
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return [item.strip() for item in str(value).split(",") if item.strip()]


def rows_to_dicts(rows):
    return [dict(row) for row in rows]


def run(host, port):
    server = ThreadingHTTPServer((host, port), DashboardHandler)
    print(f"Dashboard running at http://{host}:{port}")
    server.serve_forever()


HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>FOREO News Intelligence</title>
  <style>
    :root {
      color-scheme: light;
      --ink: #1f2933;
      --muted: #61707f;
      --line: #d8dee6;
      --panel: #ffffff;
      --bg: #f5f7fa;
      --accent: #0f766e;
      --accent-2: #9f6b00;
      --bad: #b42318;
      --good: #027a48;
      --neutral: #596579;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--ink);
      background: var(--bg);
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 24px;
      padding: 22px 28px;
      border-bottom: 1px solid var(--line);
      background: #fff;
      position: sticky;
      top: 0;
      z-index: 2;
    }
    h1 { font-size: 22px; margin: 0; letter-spacing: 0; }
    main { padding: 22px 28px 40px; }
    .controls, .grid, .split, .kpis { display: grid; gap: 14px; }
    .controls {
      grid-template-columns: 180px minmax(220px, 1fr) 150px 140px;
      align-items: end;
    }
    label { display: grid; gap: 6px; font-size: 12px; color: var(--muted); font-weight: 700; }
    input, select, button, textarea {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px 11px;
      background: #fff;
      color: var(--ink);
      font: inherit;
    }
    button {
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
      cursor: pointer;
      font-weight: 700;
    }
    button.secondary { background: #fff; color: var(--accent); }
    .kpis { grid-template-columns: repeat(5, minmax(120px, 1fr)); margin: 18px 0; }
    .panel, .metric, .article {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
    }
    .metric { padding: 16px; }
    .metric span { display: block; color: var(--muted); font-size: 12px; font-weight: 700; }
    .metric strong { display: block; margin-top: 8px; font-size: 24px; }
    .split { grid-template-columns: 1.4fr .9fr; }
    .panel { padding: 16px; min-width: 0; }
    .panel h2 { margin: 0 0 12px; font-size: 16px; }
    .bars { display: grid; gap: 8px; }
    .bar-row { display: grid; grid-template-columns: 120px 1fr 44px; gap: 10px; align-items: center; font-size: 13px; }
    .bar { height: 10px; background: #e8edf2; border-radius: 999px; overflow: hidden; }
    .bar i { display: block; height: 100%; background: var(--accent); }
    .keyword-list { display: flex; flex-wrap: wrap; gap: 8px; }
    .pill { border: 1px solid var(--line); border-radius: 999px; padding: 6px 9px; background: #fff; font-size: 12px; }
    .article { padding: 14px; margin-top: 10px; }
    .article h3 { margin: 0 0 7px; font-size: 15px; }
    .meta { color: var(--muted); font-size: 12px; display: flex; flex-wrap: wrap; gap: 8px; }
    .summary { color: #344054; line-height: 1.45; }
    .tag-positive { color: var(--good); }
    .tag-negative { color: var(--bad); }
    .tag-neutral, .tag-unscored { color: var(--neutral); }
    .query-box { display: grid; grid-template-columns: 1fr 130px; gap: 10px; }
    .article-tools { display: grid; grid-template-columns: 220px minmax(220px, 1fr); gap: 12px; margin-bottom: 12px; }
    .empty-state { color: var(--muted); line-height: 1.45; padding: 18px 0; }
    .brief-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }
    .brief-headline { font-size: 18px; line-height: 1.35; margin: 0 0 10px; }
    .compact-list { display: grid; gap: 8px; padding-left: 18px; margin: 0; color: #344054; line-height: 1.4; }
    .table { width: 100%; border-collapse: collapse; font-size: 13px; }
    .table th, .table td { text-align: left; border-bottom: 1px solid var(--line); padding: 8px 6px; vertical-align: top; }
    .table th { color: var(--muted); font-size: 12px; }
    .feed { display: grid; gap: 10px; }
    .feed-item { border: 1px solid var(--line); border-radius: 8px; padding: 12px; background: #fff; }
    .feed-item h3 { margin: 0 0 6px; font-size: 14px; }
    #answer { white-space: pre-wrap; line-height: 1.45; color: #344054; }
    canvas { width: 100%; height: 260px; border: 1px solid var(--line); border-radius: 6px; background: #fff; }
    pre { white-space: pre-wrap; max-height: 220px; overflow: auto; background: #f7f9fb; padding: 10px; border-radius: 6px; }
    @media (max-width: 980px) {
      header { position: static; align-items: flex-start; flex-direction: column; }
      .controls, .split, .kpis, .article-tools, .brief-grid { grid-template-columns: 1fr; }
      main { padding: 16px; }
      .query-box { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header>
    <h1>FOREO News Intelligence</h1>
    <div class="controls">
      <label>Start date <input id="startDate" type="date"></label>
      <label>Search <input id="search" placeholder="brand, product, market, concern"></label>
      <label>Sentiment <select id="sentiment"><option value="">All</option><option>positive</option><option>neutral</option><option>negative</option></select></label>
      <button id="refresh">Refresh data</button>
    </div>
  </header>
  <main>
    <section class="kpis">
      <div class="metric"><span>Articles</span><strong id="articleCount">0</strong></div>
      <div class="metric"><span>Sources</span><strong id="sourceCount">0</strong></div>
      <div class="metric"><span>Avg sentiment</span><strong id="avgSentiment">0.00</strong></div>
      <div class="metric"><span>First article</span><strong id="minDate">-</strong></div>
      <div class="metric"><span>Latest article</span><strong id="maxDate">-</strong></div>
    </section>

    <section class="brief-grid">
      <div class="panel">
        <h2>Executive Brief</h2>
        <p id="briefHeadline" class="brief-headline">Loading coverage brief...</p>
        <ul id="briefBullets" class="compact-list"></ul>
      </div>
      <div class="panel">
        <h2>Recommended Actions</h2>
        <ul id="briefActions" class="compact-list"></ul>
      </div>
    </section>

    <section class="split">
      <div class="panel">
        <h2>Coverage Over Time</h2>
        <canvas id="timeline" width="900" height="280"></canvas>
      </div>
      <div class="panel">
        <h2>Sentiment Mix</h2>
        <div id="sentimentBars" class="bars"></div>
      </div>
      <div class="panel">
        <h2>Top Sources</h2>
        <div id="sourceBars" class="bars"></div>
      </div>
      <div class="panel">
        <h2>Strategic Keywords</h2>
        <div id="keywords" class="keyword-list"></div>
      </div>
      <div class="panel">
        <h2>Product Signals</h2>
        <table class="table">
          <thead><tr><th>Product</th><th>Mentions</th><th>Opp.</th><th>Risk</th></tr></thead>
          <tbody id="productSignals"></tbody>
        </table>
      </div>
      <div class="panel">
        <h2>Impact Mix</h2>
        <div id="impactBars" class="bars"></div>
      </div>
      <div class="panel">
        <h2>Theme Clusters</h2>
        <div id="themeBars" class="bars"></div>
      </div>
      <div class="panel">
        <h2>Source Value Ranking</h2>
        <table class="table">
          <thead><tr><th>Source</th><th>Value</th><th>Rel.</th><th>Opp.</th></tr></thead>
          <tbody id="sourceValue"></tbody>
        </table>
      </div>
    </section>

    <section class="split" style="margin-top:14px;">
      <div class="panel">
        <h2>PR Opportunity Feed</h2>
        <div id="opportunityFeed" class="feed"></div>
      </div>
      <div class="panel">
        <h2>Risk Monitor</h2>
        <div id="riskFeed" class="feed"></div>
      </div>
    </section>

    <section class="split" style="margin-top:14px;">
      <div class="panel">
        <h2>Ask The Article Database</h2>
        <div class="query-box">
          <textarea id="question" rows="3" placeholder="What should the business team know about recent product coverage?"></textarea>
          <button id="ask">Ask</button>
        </div>
        <p id="answer"></p>
        <div id="sources"></div>
      </div>
      <div class="panel">
        <h2>Pipeline Output</h2>
        <button class="secondary" id="runFromDate">Run orchestrator from selected date</button>
        <pre id="pipelineOutput">Ready.</pre>
      </div>
    </section>

    <section class="panel" style="margin-top:14px;">
      <h2>Articles</h2>
      <div class="article-tools">
        <label>Channel
          <select id="channel"><option value="">Choose a channel</option></select>
        </label>
        <label>Find channel
          <input id="channelSearch" list="channelSuggestions" placeholder="Start typing a channel name">
          <datalist id="channelSuggestions"></datalist>
        </label>
      </div>
      <div id="articles"></div>
    </section>
  </main>

  <script>
    const state = { overview: null, intelligence: null, articles: [], sources: [] };
    const $ = (id) => document.getElementById(id);

    $("startDate").value = "2026-01-01";
    ["startDate", "search", "sentiment"].forEach(id => {
      $(id).addEventListener("input", loadAll);
    });
    $("channel").addEventListener("change", () => {
      $("channelSearch").value = $("channel").value;
      loadArticles();
    });
    $("channelSearch").addEventListener("input", handleChannelSearch);
    $("ask").addEventListener("click", ask);
    $("refresh").addEventListener("click", runPipeline);
    $("runFromDate").addEventListener("click", runPipeline);

    async function loadAll() {
      const overviewParams = overviewQueryParams();
      const [overview, intelligence, sources] = await Promise.all([
        fetch("/api/overview?" + overviewParams).then(r => r.json()),
        fetch("/api/intelligence?" + overviewParams).then(r => r.json()),
        fetch("/api/sources?" + overviewParams).then(r => r.json())
      ]);
      state.overview = overview;
      state.intelligence = intelligence;
      state.sources = sources.sources || [];
      renderOverview();
      renderIntelligence();
      renderSourceControls();
      await loadArticles();
    }

    async function loadArticles() {
      const channel = $("channel").value;
      if (!channel) {
        state.articles = [];
        renderArticles();
        return;
      }

      const articles = await fetch("/api/articles?" + articleQueryParams()).then(r => r.json());
      state.articles = articles.articles || [];
      renderArticles();
    }

    function overviewQueryParams() {
      const params = new URLSearchParams();
      if ($("startDate").value) params.set("start_date", $("startDate").value);
      return params.toString();
    }

    function articleQueryParams() {
      const params = new URLSearchParams(overviewQueryParams());
      if ($("search").value) params.set("q", $("search").value);
      if ($("sentiment").value) params.set("sentiment", $("sentiment").value);
      if ($("channel").value) params.set("source", $("channel").value);
      return params.toString();
    }

    function renderOverview() {
      const totals = state.overview.totals || {};
      $("articleCount").textContent = totals.article_count || 0;
      $("sourceCount").textContent = totals.source_count || 0;
      $("avgSentiment").textContent = Number(totals.avg_sentiment || 0).toFixed(2);
      $("minDate").textContent = totals.min_date || "-";
      $("maxDate").textContent = totals.max_date || "-";

      renderBars("sentimentBars", state.overview.sentiments, "label", "count");
      renderBars("sourceBars", state.overview.sources, "source", "count");
      renderKeywords();
      renderTimeline(state.overview.timeline || []);
    }

    function renderIntelligence() {
      const intelligence = state.intelligence || {};
      const brief = intelligence.brief || {};
      $("briefHeadline").textContent = brief.headline || "No brief is available for the selected period.";
      $("briefBullets").innerHTML = (brief.bullets || []).map(item => `<li>${escapeHtml(item)}</li>`).join("");
      $("briefActions").innerHTML = (brief.actions || []).map(item => `<li>${escapeHtml(item)}</li>`).join("");

      $("productSignals").innerHTML = (intelligence.products || []).slice(0, 8).map(row => `
        <tr>
          <td>${escapeHtml(row.product)}</td>
          <td>${row.count || 0}</td>
          <td>${score(row.opportunity)}</td>
          <td>${score(row.risk)}</td>
        </tr>
      `).join("") || `<tr><td colspan="4">No product mentions detected.</td></tr>`;

      renderBars("impactBars", intelligence.impacts || [], "label", "count");
      renderBars("themeBars", intelligence.themes || [], "label", "count");

      $("sourceValue").innerHTML = (intelligence.source_value || []).slice(0, 8).map(row => `
        <tr>
          <td>${escapeHtml(row.source)}</td>
          <td>${score(row.value_score)}</td>
          <td>${score(row.avg_relevance)}</td>
          <td>${score(row.avg_opportunity)}</td>
        </tr>
      `).join("") || `<tr><td colspan="4">No source ranking available.</td></tr>`;

      $("opportunityFeed").innerHTML = renderFeed(intelligence.opportunities || [], "No high-opportunity articles yet.");
      $("riskFeed").innerHTML = renderFeed(intelligence.risks || [], "No elevated-risk articles detected.");
    }

    function renderFeed(rows, emptyText) {
      if (!rows.length) return `<div class="empty-state">${escapeHtml(emptyText)}</div>`;
      return rows.map(article => `
        <article class="feed-item">
          <h3><a href="${escapeHtml(article.url || "#")}" target="_blank" rel="noreferrer">${escapeHtml(article.title || "Untitled")}</a></h3>
          <div class="meta">
            <span>${escapeHtml(article.source || "unknown")}</span>
            <span>${escapeHtml(article.published_date || "")}</span>
            <span>${escapeHtml(article.impact_category || "")}</span>
            <span>rel ${score(article.relevance_score)}</span>
            <span>opp ${score(article.opportunity_score)}</span>
            <span>risk ${score(article.risk_score)}</span>
          </div>
          <p class="summary">${escapeHtml(article.summary || "No summary available.")}</p>
          <div class="keyword-list">${(article.product_mentions || []).map(product => `<span class="pill">${escapeHtml(product)}</span>`).join("")}</div>
        </article>
      `).join("");
    }

    function renderBars(id, rows, labelKey, valueKey) {
      const max = Math.max(1, ...rows.map(row => row[valueKey] || 0));
      $(id).innerHTML = rows.map(row => `
        <div class="bar-row">
          <span>${escapeHtml(row[labelKey] || "unknown")}</span>
          <span class="bar"><i style="width:${((row[valueKey] || 0) / max) * 100}%"></i></span>
          <b>${row[valueKey] || 0}</b>
        </div>
      `).join("");
    }

    function renderKeywords() {
      $("keywords").innerHTML = (state.overview.keywords || []).map(row =>
        `<span class="pill">${escapeHtml(row.keyword)} (${row.count})</span>`
      ).join("");
    }

    function renderTimeline(rows) {
      const canvas = $("timeline");
      const ctx = canvas.getContext("2d");
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.strokeStyle = "#d8dee6";
      ctx.beginPath();
      ctx.moveTo(44, 18);
      ctx.lineTo(44, 238);
      ctx.lineTo(880, 238);
      ctx.stroke();
      if (!rows.length) return;

      const max = Math.max(1, ...rows.map(row => row.count));
      const width = 820 / Math.max(1, rows.length - 1);
      ctx.strokeStyle = "#0f766e";
      ctx.lineWidth = 3;
      ctx.beginPath();
      rows.forEach((row, index) => {
        const x = 50 + index * width;
        const y = 238 - (row.count / max) * 190;
        if (index === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.fillStyle = "#0f766e";
      rows.forEach((row, index) => {
        const x = 50 + index * width;
        const y = 238 - (row.count / max) * 190;
        ctx.beginPath();
        ctx.arc(x, y, 4, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.fillStyle = "#61707f";
      ctx.font = "12px system-ui";
      ctx.fillText(rows[0].date || "", 48, 262);
      ctx.fillText(rows[rows.length - 1].date || "", 780, 262);
    }

    function renderSourceControls() {
      const current = $("channel").value;
      $("channel").innerHTML = `<option value="">Choose a channel</option>` + state.sources.map(row =>
        `<option value="${escapeHtml(row.source)}">${escapeHtml(row.source)}</option>`
      ).join("");
      $("channel").value = state.sources.some(row => row.source === current) ? current : "";
      if (!$("channel").value) $("channelSearch").value = "";
      $("channelSuggestions").innerHTML = state.sources.map(row =>
        `<option value="${escapeHtml(row.source)}">${escapeHtml(row.count)} articles</option>`
      ).join("");
    }

    function handleChannelSearch() {
      const typed = $("channelSearch").value.trim().toLowerCase();
      const exact = state.sources.find(row => row.source.toLowerCase() === typed);
      if (exact) {
        $("channel").value = exact.source;
        loadArticles();
      }
    }

    function renderArticles() {
      if (!$("channel").value) {
        $("articles").innerHTML = `<div class="empty-state">Choose a channel to view its articles.</div>`;
        return;
      }

      if (!state.articles.length) {
        $("articles").innerHTML = `<div class="empty-state">No articles match the current filters for ${escapeHtml($("channel").value)}.</div>`;
        return;
      }

      $("articles").innerHTML = state.articles.map(article => `
        <article class="article">
          <h3><a href="${escapeHtml(article.url || "#")}" target="_blank" rel="noreferrer">${escapeHtml(article.title || "Untitled")}</a></h3>
          <div class="meta">
            <span>${escapeHtml(article.source || "unknown")}</span>
            <span>${escapeHtml(article.published_date || "")}</span>
            <span class="tag-${escapeHtml(article.sentiment_label || "unscored")}">${escapeHtml(article.sentiment_label || "unscored")} ${score(article.sentiment_score)}</span>
            <span>${escapeHtml(article.impact_category || "")}</span>
            <span>rel ${score(article.relevance_score)}</span>
          </div>
          <p class="summary">${escapeHtml(article.summary || "No summary available.")}</p>
          <div class="keyword-list">${(article.product_mentions || []).map(product => `<span class="pill">${escapeHtml(product)}</span>`).join("")}</div>
          <div class="keyword-list">${(article.keywords || []).map(k => `<span class="pill">${escapeHtml(k)}</span>`).join("")}</div>
        </article>
      `).join("");
    }

    async function ask() {
      $("answer").textContent = "Thinking...";
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: $("question").value, start_date: $("startDate").value })
      }).then(r => r.json());
      $("answer").textContent = response.answer;
      $("sources").innerHTML = (response.sources || []).map(source =>
        `<p class="meta"><a href="${escapeHtml(source.url || "#")}" target="_blank">${escapeHtml(source.title)}</a> ${escapeHtml(source.source || "")} ${escapeHtml(source.published_date || "")}</p>`
      ).join("");
    }

    async function runPipeline() {
      $("pipelineOutput").textContent = "Running orchestrator. This can take a while...";
      const response = await fetch("/api/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start_date: $("startDate").value })
      }).then(r => r.json());
      $("pipelineOutput").textContent = [
        "OK: " + response.ok,
        "Return code: " + response.returncode,
        response.stdout,
        response.stderr
      ].join("\n\n");
      await loadAll();
    }

    function score(value) {
      return value === null || value === undefined ? "" : Number(value).toFixed(2);
    }

    function escapeHtml(value) {
      return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[char]));
    }

    loadAll();
  </script>
</body>
</html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the FOREO news intelligence dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    run(args.host, args.port)

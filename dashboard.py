import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from database.db import DB_NAME, init_db
from enrichment import DEFAULT_OLLAMA_URL, article_text, load_env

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
               sentiment_label, sentiment_score, sentiment_rationale, business_insights
        FROM articles
        {where_clause}
        ORDER BY date(published_date) DESC, id DESC
        LIMIT 100
    """, params).fetchall())

    for row in rows:
        row["keywords"] = parse_json_list(row.get("keywords"))
        row["business_insights"] = parse_json_list(row.get("business_insights"))

    conn.close()
    return {"articles": rows}


def answer_question(body):
    question = (body.get("question") or "").strip()
    start_date = body.get("start_date") or ""

    if not question:
        return {"answer": "Ask a question about the article database first.", "sources": []}

    conn = connect()
    params = []
    clauses = ["(title LIKE ? OR content LIKE ? OR summary LIKE ? OR keywords LIKE ?)"]
    terms = [term for term in question.split() if len(term) > 3][:6]
    like_query = "%" + "%".join(terms or [question]) + "%"
    params.extend([like_query, like_query, like_query, like_query])

    if start_date:
        clauses.append("date(published_date) >= date(?)")
        params.append(start_date)

    rows = rows_to_dicts(conn.execute(f"""
        SELECT id, source, title, url, published_date, content, summary, sentiment_label, sentiment_score
        FROM articles
        WHERE {' AND '.join(clauses)}
        ORDER BY date(published_date) DESC
        LIMIT 8
    """, params).fetchall())

    if not rows:
        rows = rows_to_dicts(conn.execute("""
            SELECT id, source, title, url, published_date, content, summary, sentiment_label, sentiment_score
            FROM articles
            ORDER BY date(published_date) DESC
            LIMIT 8
        """).fetchall())

    conn.close()

    env = load_env()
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
        "Ollama is not configured, so this is a retrieval summary rather than a generated answer.\n"
        + "\n".join(themes)
    )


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
      grid-template-columns: 180px minmax(220px, 1fr) 150px 150px 140px;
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
    #answer { white-space: pre-wrap; line-height: 1.45; color: #344054; }
    canvas { width: 100%; height: 260px; border: 1px solid var(--line); border-radius: 6px; background: #fff; }
    pre { white-space: pre-wrap; max-height: 220px; overflow: auto; background: #f7f9fb; padding: 10px; border-radius: 6px; }
    @media (max-width: 980px) {
      header { position: static; align-items: flex-start; flex-direction: column; }
      .controls, .split, .kpis { grid-template-columns: 1fr; }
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
      <label>Source <select id="source"><option value="">All</option></select></label>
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
      <div id="articles"></div>
    </section>
  </main>

  <script>
    const state = { overview: null, articles: [] };
    const $ = (id) => document.getElementById(id);

    $("startDate").value = "2026-01-01";
    ["startDate", "search", "sentiment", "source"].forEach(id => {
      $(id).addEventListener("input", loadAll);
    });
    $("ask").addEventListener("click", ask);
    $("refresh").addEventListener("click", runPipeline);
    $("runFromDate").addEventListener("click", runPipeline);

    async function loadAll() {
      const params = queryParams();
      const [overview, articles] = await Promise.all([
        fetch("/api/overview?" + params).then(r => r.json()),
        fetch("/api/articles?" + params).then(r => r.json())
      ]);
      state.overview = overview;
      state.articles = articles.articles;
      renderOverview();
      renderArticles();
    }

    function queryParams() {
      const params = new URLSearchParams();
      ["startDate", "search", "sentiment", "source"].forEach(id => {
        const key = id === "startDate" ? "start_date" : id === "search" ? "q" : id;
        if ($(id).value) params.set(key, $(id).value);
      });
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
      updateSourceOptions(state.overview.sources || []);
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

    function updateSourceOptions(sources) {
      const current = $("source").value;
      $("source").innerHTML = `<option value="">All</option>` + sources.map(row =>
        `<option value="${escapeHtml(row.source)}">${escapeHtml(row.source)}</option>`
      ).join("");
      $("source").value = current;
    }

    function renderArticles() {
      $("articles").innerHTML = state.articles.map(article => `
        <article class="article">
          <h3><a href="${escapeHtml(article.url || "#")}" target="_blank" rel="noreferrer">${escapeHtml(article.title || "Untitled")}</a></h3>
          <div class="meta">
            <span>${escapeHtml(article.source || "unknown")}</span>
            <span>${escapeHtml(article.published_date || "")}</span>
            <span class="tag-${escapeHtml(article.sentiment_label || "unscored")}">${escapeHtml(article.sentiment_label || "unscored")} ${score(article.sentiment_score)}</span>
          </div>
          <p class="summary">${escapeHtml(article.summary || "No summary available.")}</p>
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

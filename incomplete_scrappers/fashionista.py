import requests
from bs4 import BeautifulSoup
from datetime import datetime
from newspaper import Article
import json
import time

RSS_URL = "https://news.google.com/rss/search?q=foreo+site:fashionista.com"
KEYWORD = "foreo"
SOURCE = "fashionista"


# -----------------------------
# Resolve Google News URL
# -----------------------------
def resolve_google_news_url(url):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept-Language": "en-US,en;q=0.9"
        }

        session = requests.Session()
        res = session.get(url, headers=headers, allow_redirects=True, timeout=10)

        return res.url

    except Exception as e:
        print(f"Resolve error: {e}")
        return None


# -----------------------------
# Get links from RSS
# -----------------------------
def get_links_from_rss():
    res = requests.get(RSS_URL, headers={"User-Agent": "Mozilla/5.0"})
    soup = BeautifulSoup(res.content, "xml")

    articles = []

    for item in soup.find_all("item"):
        title = item.find("title").text
        google_link = item.find("link").text
        pub_date = item.find("pubDate").text

        articles.append({
            "title": title,
            "google_url": google_link,
            "published_date": pub_date
        })

    return articles


# -----------------------------
# Scrape article
# -----------------------------
def scrape_article(url):
    try:
        article = Article(url)
        article.download()
        article.parse()

        if not article.text.strip():
            raise Exception("Empty content")

        return (
            article.title,
            article.text,
            article.authors[0] if article.authors else None,
            article.publish_date
        )

    except:
        # fallback: BeautifulSoup
        try:
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"})
            soup = BeautifulSoup(res.text, "html.parser")

            title_tag = soup.find("h1")
            title = title_tag.get_text(strip=True) if title_tag else None

            article_body = soup.find("article") or soup.find("main")

            if article_body:
                paragraphs = article_body.find_all("p")
            else:
                paragraphs = soup.find_all("p")

            content = " ".join(p.get_text() for p in paragraphs)

            return title, content, None, None

        except Exception as e:
            print(f"Error scraping {url}: {e}")
            return None, None, None, None


# -----------------------------
# Main runner
# -----------------------------
def run():
    results = []

    rss_articles = get_links_from_rss()
    print(f"Found {len(rss_articles)} RSS entries")

    for item in rss_articles:
        time.sleep(1)  # avoid rate limits

        print("\n---")

        google_url = item["google_url"]
        real_url = resolve_google_news_url(google_url)

        print("Resolved URL:", real_url)

        if not real_url or "fashionista.com" not in real_url:
            print("❌ Skipped: invalid or non-target URL")
            continue

        title, content, author, pub_date_scraped = scrape_article(real_url)

        print("Content length:", len(content) if content else 0)

        if not content:
            print("❌ Skipped: no content")
            continue

        combined_text = (content + " " + (title or "")).lower()
        if KEYWORD not in combined_text:
            print("❌ Skipped: keyword not found")
            continue

        print("✅ Passed filters")

        results.append({
            "source": SOURCE,
            "title": title or item["title"],
            "url": real_url,
            "published_date": (
                pub_date_scraped.isoformat() if pub_date_scraped else item["published_date"]
            ),
            "author": author,
            "content": content,
            "summary": content[:300],
            "keywords": [KEYWORD],
            "scraped_at": datetime.utcnow().isoformat()
        })

    return results


# -----------------------------
# Run
# -----------------------------
def main():
    data = run()
    print("\n--- FINAL OUTPUT ---\n")
    print(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

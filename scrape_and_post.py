import os, json, time, hashlib, html
from pathlib import Path
import requests, feedparser
from bs4 import BeautifulSoup

LD_ID = os.environ["LD_ID"]
LD_APIPASS = os.environ["LD_APIPASS"]
BLOG_NAME = os.environ["BLOG_NAME"]
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN", "3"))
CATEGORY = os.getenv("CATEGORY", "自動投稿")

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
STATE_FILE = DATA / "posted.json"
SOURCES_FILE = ROOT / "sources.txt"

ARTICLE_API = f"https://livedoor.blogcms.jp/atompub/{BLOG_NAME}/article"
HEADERS = {"Content-Type": "application/atom+xml;type=entry"}
TIMEOUT = 40

session = requests.Session()
session.headers.update({"User-Agent": "autoblog-scraper/1.0 (+github actions)"})
session.verify = True

def load_state():
    if STATE_FILE.exists():
        try:
            return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    return set()

def save_state(done):
    STATE_FILE.write_text(json.dumps(sorted(done), ensure_ascii=False, indent=2), encoding="utf-8")

def load_sources():
    if not SOURCES_FILE.exists():
        return []
    out = []
    for line in SOURCES_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line)
    return out

def is_feed(url):
    try:
        d = feedparser.parse(url)
        return bool(getattr(d, "entries", None))
    except Exception:
        return False

def fetch_feed_items(url):
    d = feedparser.parse(url)
    items = []
    for e in d.entries[:20]:
        link = e.get("link") or ""
        title = (e.get("title") or link or "No title").strip()
        body_html = ""
        if e.get("content"):
            try:
                body_html = e.content[0].value or ""
            except Exception:
                pass
        if not body_html:
            body_html = e.get("summary", "") or ""
        items.append({
            "title": title,
            "link": link,
            "body_html": body_html,
            "published": e.get("published", "") or e.get("updated", ""),
            "source": url,
        })
    return items

def extract_main_html(url):
    # best-effort main content extraction
    r = session.get(url, timeout=TIMEOUT)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    title = ""
    if soup.find("h1"):
        title = soup.find("h1").get_text(strip=True)
    if not title and soup.title:
        title = soup.title.get_text(strip=True)
    if not title:
        title = url
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    main = (
        soup.find("article")
        or soup.find("main")
        or soup.select_one("#content, .content, .post, .entry, .article, #main, .main")
        or soup.body
    )
    body_html = ""
    if main:
        body_html = "".join(str(x) for x in main.contents)
    else:
        body_html = html.escape(r.text[:2000])
    return title, body_html

def build_atom(title, body_html, category, source_url):
    body_html = body_html + f'<hr><p>出典：<a href="{source_url}">{html.escape(source_url)}</a></p>'
    return f'''<?xml version="1.0" encoding="utf-8"?>
<entry xmlns="http://www.w3.org/2005/Atom">
  <title>{html.escape(title)}</title>
  <content type="html">{body_html}</content>
  <category term="{html.escape(category)}" />
</entry>'''.strip()

def post_entry(title, body_html, source_url):
    xml = build_atom(title, body_html, CATEGORY, source_url)
    resp = session.post(ARTICLE_API, data=xml.encode("utf-8"),
                        headers=HEADERS, auth=(LD_ID, LD_APIPASS), timeout=TIMEOUT)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Post failed: {resp.status_code} {resp.text[:300]}")

def main():
    sources = load_sources()
    if not sources:
        print("sources.txt が空です。URLを追加してください。")
        return
    done = load_state()
    posted_this_run = 0
    candidates = []
    for src in sources:
        try:
            if is_feed(src):
                for item in fetch_feed_items(src):
                    link = item["link"] or src
                    if link and link not in done:
                        candidates.append(("feed", item))
            else:
                if src not in done:
                    candidates.append(("page", {"link": src, "source": src}))
        except Exception as e:
            print(f"[WARN] source error: {src} => {e}")
    def score(item):
        typ, data = item
        ts = data.get("published", "")
        return ts or ""
    candidates.sort(key=score, reverse=True)
    for typ, data in candidates:
        if posted_this_run >= MAX_POSTS_PER_RUN:
            break
        try:
            if typ == "feed":
                title = data["title"]
                link = data["link"] or data["source"]
                body_html = data["body_html"]
                if not body_html:
                    title, body_html = extract_main_html(link)
            else:
                link = data["link"]
                title, body_html = extract_main_html(link)
            post_entry(title, body_html, link)
            done.add(link)
            posted_this_run += 1
            print(f"[OK] posted: {title} | {link}")
            time.sleep(2)
        except Exception as e:
            print(f"[FAIL] {data.get('link', data.get('source','?'))}: {e}")
    save_state(done)
    print(f"posted_this_run={posted_this_run} / candidates={len(candidates)}")

if __name__ == "__main__":
    main()

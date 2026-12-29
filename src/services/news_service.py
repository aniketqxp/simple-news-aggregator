import re
import threading
import time
import unicodedata
import requests
import urllib.parse
from typing import Optional, List, Dict, Tuple
from collections import OrderedDict
from urllib.parse import urlparse, urlsplit, urlunsplit, parse_qsl, urlencode
from bs4 import BeautifulSoup
from googlenewsdecoder.decoderv3 import decode_google_news_url as gnewsdecoder
from newspaper import Article
import concurrent.futures

from src.core.config import (
    logger, UA, REQUEST_TIMEOUT, CACHE_EXPIRY_SECONDS, MAX_CACHE_ENTRIES,
    MAX_RSS_CANDIDATES, LOCAL_LOGO
)

# ---------------------------------------------------------------------------
# LRU Cache (shared by the worker threads and concurrent requests)
# ---------------------------------------------------------------------------
article_cache: OrderedDict[str, Tuple[Dict, float]] = OrderedDict()
_cache_lock = threading.Lock()

def _cache_put(key: str, value: Dict) -> None:
    with _cache_lock:
        article_cache[key] = (dict(value), time.time())
        article_cache.move_to_end(key)
        while len(article_cache) > MAX_CACHE_ENTRIES:
            article_cache.popitem(last=False)

def _cache_get(key: str) -> Optional[Dict]:
    with _cache_lock:
        entry = article_cache.get(key)
        if entry is None:
            return None
        data, ts = entry
        if time.time() - ts >= CACHE_EXPIRY_SECONDS:
            del article_cache[key]
            return None
        article_cache.move_to_end(key)
        return dict(data)

# ---------------------------------------------------------------------------
# Article Extraction (text only: remote images are never fetched or returned)
# ---------------------------------------------------------------------------
def fetch_and_parse_article(real_link: str) -> Dict:
    """
    Downloads and parses a news article for a text snippet.

    Only successful extractions are cached, so a transient failure is retried on
    the next request. The timeout applies per socket operation; newspaper4k
    offers no total deadline or response size cap.
    """
    cached = _cache_get(real_link)
    if cached: return cached

    data = {"snippet": ""}
    try:
        article = Article(
            real_link,
            browser_user_agent=UA,
            timeout=REQUEST_TIMEOUT,
            fetch_images=False,
            follow_meta_refresh=False,
            allow_binary_content=False,
        )
        article.download()
        article.parse()

        if article.text:
            cleaned = article.text.strip().replace("\n", " ")
            data["snippet"] = cleaned[:200] + "..." if len(cleaned) > 200 else cleaned

    except Exception as e:
        logger.warning(f"Extraction failed for {real_link[:60]}: {e}")
        return data

    if data["snippet"]:
        _cache_put(real_link, data)
    return data

# ---------------------------------------------------------------------------
# URL / Title Normalisation and Deduplication
# ---------------------------------------------------------------------------
_TRACKING_PARAMS = {"fbclid", "gclid"}

def safe_link(link: str) -> str:
    """Return the link only if it is an absolute http(s) URL, else '#'."""
    try:
        parts = urlsplit(link.strip())
        if parts.scheme.lower() in ("http", "https") and parts.hostname:
            return link.strip()
    except ValueError:
        pass
    return "#"

def normalize_url(link: str) -> str:
    """Comparison key for a URL; '' when the link is unusable."""
    if safe_link(link) == "#":
        return ""
    parts = urlsplit(link.strip())
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    default_port = ":443" if scheme == "https" else ":80"
    if netloc.endswith(default_port):
        netloc = netloc[: -len(default_port)]
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    )
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), urlencode(query), ""))

def normalize_title(title: str, source: str = "") -> str:
    """
    Comparison key for a headline: drops the ' - Publisher' suffix that matches
    the item's own source, then ignores case, punctuation and spacing.
    """
    text = unicodedata.normalize("NFKC", title).casefold().strip()
    suffix = f" - {unicodedata.normalize('NFKC', source).casefold().strip()}"
    if source and text.endswith(suffix):
        text = text[: -len(suffix)]
    text = "".join(" " if unicodedata.category(c).startswith("P") else c for c in text)
    text = re.sub(r"\s+", " ", text).strip()
    return "" if text == "untitled story" else text

class _Deduper:
    """Keeps the first item per URL/title and records attribution of the rest."""

    def __init__(self) -> None:
        self.items: List[Dict] = []
        self._seen: Dict[Tuple[str, str], Dict] = {}

    def add(self, item: Dict) -> None:
        keys = [
            key for key in (
                ("url", normalize_url(item["link"])),
                ("title", normalize_title(item["title"], item["source"])),
            ) if key[1]
        ]
        kept = next((self._seen[k] for k in keys if k in self._seen), None)
        if kept is None:
            kept = item
            self.items.append(item)
        else:
            own = {f: item[f] for f in ("source", "link", "pubDate")}
            for entry in [own, *item["also_reported_by"]]:
                if entry not in kept["also_reported_by"]:
                    kept["also_reported_by"].append(entry)
        for key in keys:
            self._seen.setdefault(key, kept)

# ---------------------------------------------------------------------------
# Per-Item Processing
# ---------------------------------------------------------------------------
def parse_rss_item(item) -> Dict:
    """Reads one RSS <item> into a response dict. Makes no network calls."""
    title = item.title.text if item.title else "Untitled Story"
    link = item.link.text if item.link else "#"
    pub_date = item.pubDate.text if item.pubDate else ""
    source = item.source.text if item.source else ""

    # RSS description as snippet fallback (always available)
    description = item.description.text if item.description else ""
    desc_soup = BeautifulSoup(description, "html.parser")
    text_content = desc_soup.get_text(separator=" ", strip=True)
    fallback_snippet = text_content[:180] + "..." if len(text_content) > 180 else text_content
    if not fallback_snippet or fallback_snippet.startswith("..."):
        fallback_snippet = "Click to read the full story."

    return {
        "title": title,
        "link": safe_link(link),
        "pubDate": pub_date,
        "source": source,
        "logo": LOCAL_LOGO,
        "thumbnail": "",
        "snippet": fallback_snippet,
        "also_reported_by": [],
    }

def process_news_item(entry: Dict) -> Dict:
    """
    Enriches one parsed RSS entry:
    1. Decodes the obfuscated Google News redirect URL.
    2. Extracts a text snippet from the real article page.

    Step 1 depends on the `googlenewsdecoder` library successfully calling
    Google's internal batchexecute API. This is subject to rate-limiting, and
    the library sets no timeout on that call.
    Step 2 depends on the publisher allowing scraping.
    """
    final_item = dict(entry)
    link = entry["link"]
    if link == "#":
        return final_item

    # --- Step 1: Decode Google News redirect URL ---
    if urlparse(link).hostname == "news.google.com":
        real_link = ""
        try:
            decoded = gnewsdecoder(link)
            if isinstance(decoded, dict) and decoded.get("status"):
                real_link = decoded.get("decoded_url") or decoded.get("url") or ""
            elif isinstance(decoded, str):
                real_link = decoded
        except Exception as e:
            logger.warning(f"URL decoding failed for {link[:60]}: {e}")
        real_link = safe_link(real_link)
        if real_link == "#":
            logger.warning(f"No usable decoded URL for {link[:60]}")
            return final_item
    else:
        real_link = link

    final_item["link"] = real_link

    # --- Step 2: Extract a better snippet ---
    meta = fetch_and_parse_article(real_link)
    if meta["snippet"]:
        final_item["snippet"] = meta["snippet"]

    return final_item

# ---------------------------------------------------------------------------
# Main Fetch (Parallel with conservative concurrency)
# ---------------------------------------------------------------------------
def fetch_news_results(query: str, limit: int = 15) -> List[Dict]:
    """
    Fetches news from the Google News RSS feed and enriches each item.

    Concurrency is capped at 5 workers to reduce the risk of triggering
    Google's rate-limiting on the URL decoder API.
    """
    encoded_query = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-US&gl=US&ceid=US:en"

    try:
        response = requests.get(url, headers={"User-Agent": UA}, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
    except Exception as e:
        logger.error(f"RSS fetch failed: {e}")
        return []

    soup = BeautifulSoup(response.content, "xml")

    # Dedup the raw feed first, so the limit counts unique stories
    feed = _Deduper()
    for item in soup.find_all("item")[:MAX_RSS_CANDIDATES]:
        feed.add(parse_rss_item(item))

    # Different redirect links can resolve to one publisher URL, so dedup again
    # after decoding and backfill from the remaining candidates.
    pending = feed.items
    results = _Deduper()
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        while pending and len(results.items) < limit:
            needed = limit - len(results.items)
            batch, pending = pending[:needed], pending[needed:]
            for item in executor.map(process_news_item, batch):
                results.add(item)

    return results.items

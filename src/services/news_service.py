import re
import threading
import time
import unicodedata
import urllib.parse
from typing import Optional, List, Dict, Tuple
from collections import OrderedDict
from urllib.parse import urlparse, urlsplit, urlunsplit, parse_qsl, urlencode
from bs4 import BeautifulSoup
import concurrent.futures
import copy

try:
    from googlenewsdecoder.decoderv3 import decode_google_news_url as gnewsdecoder
except ImportError:  # pragma: no cover - optional when decoder is disabled
    gnewsdecoder = None

try:
    from newspaper import Article
except ImportError:  # pragma: no cover - optional when extraction uses BS4 fallback
    Article = None

from src.core.config import (
    logger, UA, REQUEST_TIMEOUT, FEED_FETCH_DEADLINE_SECONDS, MAX_REDIRECTS,
    MAX_RSS_BYTES, MAX_ARTICLE_BYTES, CACHE_EXPIRY_SECONDS, MAX_CACHE_ENTRIES,
    MAX_RSS_CANDIDATES, LOCAL_LOGO, ENABLE_GNEWS_DECODER, ENABLE_PUBLISHER_FETCH,
)
from src.services.safe_fetch import FetchError, bounded_get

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
def _extract_snippet_from_html(html_text: str, url: str) -> str:
    """Parse already-downloaded bounded HTML into a <=200-char snippet."""
    if not html_text:
        return ""

    if Article is not None:
        article = Article(
            url,
            browser_user_agent=UA,
            timeout=REQUEST_TIMEOUT,
            fetch_images=False,
            follow_meta_refresh=False,
            allow_binary_content=False,
        )
        article.set_html(html_text)
        article.parse()
        if article.text:
            cleaned = article.text.strip().replace("\n", " ")
            return cleaned[:200] + "..." if len(cleaned) > 200 else cleaned
        return ""

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    return text[:200] + "..." if len(text) > 200 else text


def fetch_and_parse_article(real_link: str, deadline: Optional[float] = None) -> Dict:
    """
    Downloads and parses a news article for a text snippet using the bounded
    fetch client.

    Fail-closed by default: when ENABLE_PUBLISHER_FETCH is False, no outbound
    publisher request is made and an empty snippet is returned (RSS description
    remains the fallback). Only successful extractions are cached.
    """
    cached = _cache_get(real_link)
    if cached: return cached

    data = {"snippet": ""}
    if not ENABLE_PUBLISHER_FETCH:
        return data

    remaining = REQUEST_TIMEOUT if deadline is None else max(0.0, deadline - time.monotonic())
    if remaining <= 0:
        logger.warning(f"Skipping extraction for {real_link[:60]}: deadline exceeded")
        return data

    try:
        response = bounded_get(
            real_link,
            headers={"User-Agent": UA},
            deadline_seconds=min(float(REQUEST_TIMEOUT), remaining),
            max_bytes=MAX_ARTICLE_BYTES,
            max_redirects=MAX_REDIRECTS,
            allowed_schemes=("https", "http"),
            allowed_content_types=("text/html", "application/xhtml+xml"),
        )
        html_text = response.content.decode("utf-8", errors="replace")
        snippet = _extract_snippet_from_html(html_text, response.url)
        if snippet:
            data["snippet"] = snippet
    except FetchError as e:
        logger.warning(f"Bounded extraction refused/failed for {real_link[:60]}: {e}")
        return data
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

def process_news_item(entry: Dict, deadline: Optional[float] = None) -> Dict:
    """
    Enriches one parsed RSS entry:
    1. Optionally decodes obfuscated Google News redirect URLs (disabled by
       default because googlenewsdecoder v0.1.2 sets no timeout or body cap on
       its internal batchexecute POST).
    2. Optionally fetches and extracts a bounded text snippet from the
       publisher page (disabled by default; opt-in).
    """
    final_item = dict(entry)
    link = entry["link"]
    if link == "#":
        return final_item

    # --- Step 1: Decode Google News redirect URL (fail-closed by default) ---
    if urlparse(link).hostname == "news.google.com":
        if not ENABLE_GNEWS_DECODER or gnewsdecoder is None:
            return final_item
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

    # --- Step 2: Extract a better snippet (bounded & fail-closed by default) ---
    meta = fetch_and_parse_article(real_link, deadline=deadline)
    if meta["snippet"]:
        final_item["snippet"] = meta["snippet"]

    return final_item

# ---------------------------------------------------------------------------
# Main Fetch (Parallel with conservative concurrency)
# ---------------------------------------------------------------------------
_inflight_lock = threading.Lock()
_inflight: Dict[Tuple[str, int], concurrent.futures.Future] = {}
# Reject excess work rather than accumulating unbounded queued requests.
_fetch_slots = threading.BoundedSemaphore(5)
_request_slots = threading.BoundedSemaphore(20)


class NewsServiceBusy(Exception):
    """A caller or distinct operation could not be admitted."""


def fetch_news_results(query: str, limit: int = 15) -> List[Dict]:
    """Share concurrent identical requests and bound admitted work per process."""
    if not _request_slots.acquire(blocking=False):
        raise NewsServiceBusy()
    key = (query, limit)
    try:
        with _inflight_lock:
            future = _inflight.get(key)
            owner = future is None
            if owner:
                if not _fetch_slots.acquire(blocking=False):
                    raise NewsServiceBusy()
                future = concurrent.futures.Future()
                _inflight[key] = future
        if not owner:
            try:
                return copy.deepcopy(future.result(timeout=FEED_FETCH_DEADLINE_SECONDS))
            except concurrent.futures.TimeoutError:
                return []
        try:
            result = _fetch_news_results(query, limit)
            owner_result = copy.deepcopy(result)
            future.set_result(result)
            return owner_result
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with _inflight_lock:
                del _inflight[key]
                _fetch_slots.release()
    finally:
        _request_slots.release()


def _fetch_news_results(query: str, limit: int = 15) -> List[Dict]:
    """
    Fetches news from the Google News RSS feed and enriches each item.

    RSS fetching is bounded by scheme/host/IP validation, manual redirect
    validation, a total elapsed deadline, and a streaming byte cap. Concurrency
    is capped at 5 workers.
    """
    encoded_query = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-US&gl=US&ceid=US:en"
    feed_deadline = time.monotonic() + FEED_FETCH_DEADLINE_SECONDS

    try:
        response = bounded_get(
            url,
            headers={"User-Agent": UA},
            deadline_seconds=REQUEST_TIMEOUT,
            max_bytes=MAX_RSS_BYTES,
            max_redirects=MAX_REDIRECTS,
            allowed_schemes=("https",),
            allowed_hosts=("news.google.com",),
        )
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
    # Local processing does not need a separate thread pool per request.
    if not ENABLE_GNEWS_DECODER and not ENABLE_PUBLISHER_FETCH:
        for entry in pending:
            if len(results.items) >= limit or time.monotonic() >= feed_deadline:
                break
            results.add(process_news_item(entry, deadline=feed_deadline))
        return results.items

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        while pending and len(results.items) < limit:
            if time.monotonic() >= feed_deadline:
                logger.warning("Feed fetch deadline reached before processing remaining items")
                break
            needed = limit - len(results.items)
            batch, pending = pending[:needed], pending[needed:]
            for item in executor.map(lambda entry: process_news_item(entry, deadline=feed_deadline), batch):
                results.add(item)

    return results.items

import logging
import os

# ---------------------------------------------------------------------------
# Logging Configuration
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("feed")

# ---------------------------------------------------------------------------
# Application Constants
# ---------------------------------------------------------------------------
APP_TITLE = "Feed — News Aggregator API"
APP_DESCRIPTION = "Real-time news aggregation with article extraction and deduplication."
APP_VERSION = "1.0.0"

REQUEST_TIMEOUT = 10  # seconds — total elapsed deadline per bounded HTTP fetch
FEED_FETCH_DEADLINE_SECONDS = 20  # seconds — overall deadline for one /fetch-news request
MAX_REDIRECTS = 3  # maximum validated redirect hops per outbound request
MAX_RSS_BYTES = 2 * 1024 * 1024  # 2 MiB streaming cap for RSS responses
MAX_ARTICLE_BYTES = 1 * 1024 * 1024  # 1 MiB streaming cap for article HTML
CACHE_EXPIRY_SECONDS = 1800  # 30 minutes
MAX_CACHE_ENTRIES = 500  # cap to prevent unbounded memory growth

# Fail-closed defaults for outbound enrichment paths whose underlying
# libraries cannot enforce address pinning or hard socket/body bounds.
# - ENABLE_GNEWS_DECODER: googlenewsdecoder v0.1.2 makes an un-timeout'd,
#   unbounded POST to batchexecute for AU_yqL tokens. Disabled by default.
# - ENABLE_PUBLISHER_FETCH: requests/urllib3 resolves DNS at connect time
#   without IP pinning (DNS rebinding TOCTOU remains possible). Disabled by
#   default; enable only behind an egress-filtered network or SSRF-safe proxy.
ENABLE_GNEWS_DECODER = os.getenv("ENABLE_GNEWS_DECODER", "false").lower() == "true"
ENABLE_PUBLISHER_FETCH = os.getenv("ENABLE_PUBLISHER_FETCH", "false").lower() == "true"

# Default User-Agent for outbound scraping requests
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# Feed Processing
# ---------------------------------------------------------------------------
MAX_RSS_CANDIDATES = 50  # raw RSS items examined per request

# Remote images are disabled; every story uses this bundled placeholder.
LOCAL_LOGO = "/assets/publisher.svg"

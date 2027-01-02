# Feed: Real-Time News Aggregator

![Python Version](https://img.shields.io/badge/python-3.11%2B-blue?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110.0-009688?style=flat-square&logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green?style=flat-square)

**Live portfolio exhibit:** [news.aniketshinde.dev](https://news.aniketshinde.dev) *(static synthetic preview — precomputed responses over invented publishers and stories, with no live upstream scraping).*

Feed is a news aggregation application that fetches RSS feeds, deduplicates stories while preserving publisher attribution, and renders a text-first interface with bounded per-process concurrency and explicit overload recovery.

![Approved v2 static exhibit captured from synthetic data](./news-demo/static-v2-desktop.png)

*Current approved v2 exhibit live at [news.aniketshinde.dev](https://news.aniketshinde.dev) (synthetic data, text-first cards, no publisher images or third-party article content; [simulated 503 busy/retry state](news-demo/static-v2-desktop-busy.png), [mobile capture](news-demo/no-image-mobile.png), [no-image notes](news-demo/NO-IMAGE.md)).*

## System Architecture

The following diagram illustrates the data flow and system components:

```mermaid
graph TD
    %% Client Layer
    U([User]) -->|Browser| FE[Vanilla JS Frontend]
    AI([AI Agent]) -->|Context Request| MCP{MCP Interface}
    
    %% Application Layer
    FE -->|API Query| BE[FastAPI Backend]
    MCP -->|Tool Execution| BE
    
    subgraph "Data Enrichment Pipeline"
        direction TB
        RSS[/Google News RSS/] -->|Raw Items| DEC(googlenewsdecoder)
        DEC -->|Resolved Links| SCR(newspaper4k)
        SCR -->|Text Snippets| BE
    end
    
    BE -->|1. Triggers Fetch| RSS
    
    %% Response Layer
    BE -->|Enriched JSON| FE
    BE -->|Structured Context| MCP
    
    %% Styling
    style U fill:#2d3436,stroke:#000,color:#fff
    style AI fill:#2d3436,stroke:#000,color:#fff
    style FE fill:#0984e3,stroke:#000,color:#fff
    style MCP fill:#6c5ce7,stroke:#000,color:#fff
    style BE fill:#00b894,stroke:#000,color:#fff
    style RSS fill:#fdcb6e,stroke:#000,color:#000
    style DEC fill:#e17055,stroke:#000,color:#fff
    style SCR fill:#d63031,stroke:#000,color:#fff
```

## Key Capabilities

*   **Bounded Concurrency & Coalescing**: Each Python process admits at most **5** distinct in-flight `(query, limit)` operations and **20** concurrent callers (followers included). Identical concurrent requests share one in-flight operation; followers wait up to **20 seconds** (`FEED_FETCH_DEADLINE_SECONDS`) and receive independent deep copies. Slots are released on both success and failure, with no feed result or failure cache across completed requests.
*   **Explicit Overload Recovery**: Admission is non-blocking. Excess callers receive HTTP **503** with `Retry-After: 5` (a bounded suggestion, not a capacity guarantee). Upstream failure, empty results, or follower timeouts return HTTP **502** without `Retry-After`; unexpected processing exceptions return HTTP **500** and release capacity. In the browser, the UI displays a busy message for 503 (only displaying positive integer `Retry-After` values up to 60 seconds), never auto-retries, and provides a manual **Retry** button that forces a fresh request. Superseded requests cannot overwrite the current view.
*   **Deduplication with Attribution**: Stories are merged by normalised URL or headline before the result limit applies. Each merged publisher, link and date is kept in `also_reported_by`.
*   **Optional Enrichment (Disabled by Default)**: Local-only processing runs without a per-request thread pool when `ENABLE_GNEWS_DECODER` and `ENABLE_PUBLISHER_FETCH` are `false` (the default). When either opt-in path is enabled, items are processed on up to 5 worker threads within the 20-second request deadline. `newspaper4k` (with a BeautifulSoup fallback) extracts a short text snippet when enabled; only successful extractions are cached (500-entry LRU, 30-minute lazy per-key expiry).
*   **No Remote Images**: The API returns no publisher image URLs, uses the bundled placeholder asset, and the former image proxy has been removed.

## Checks & Evidence

There is no automated CI workflow (`.github/workflows`) in this repository, so no CI build-status badge is shown. Local verification is documented in the committed reports:

*   Basic check runner: `python scripts/check.py` (runs `tests/` via `pytest` with no network required and opens the demo pages in headless Chromium).
*   Bounded admission & recovery tests: `python -m pytest -q tests/test_api_resource_bounds.py` (4 synchronized synthetic-upstream tests covering distinct/identical overload, shared failure, and exception slot release; see [docs/OVERLOAD-RECOVERY.md](docs/OVERLOAD-RECOVERY.md)).
*   Full suite recorded in [docs/OVERLOAD-RECOVERY.md](docs/OVERLOAD-RECOVERY.md): **99 passed, 1 skipped, 9 warnings** on simulated and local socket fixtures (not live upstream servers).
*   Historical baseline comparison before the 503 admission change: [docs/API-RESOURCE-BOUNDS.md](docs/API-RESOURCE-BOUNDS.md).
*   Optional integrated browser retry regression: `python -m tools.overload_regression` (requires `requirements.txt`, Node 22+, and Chrome or Chromium; see [docs/APPLICATION-INTEGRATION.md](docs/APPLICATION-INTEGRATION.md)).

## Offline Demo

A replay of the pipeline over invented data, with no network access (the public static exhibit is hosted at [news.aniketshinde.dev](https://news.aniketshinde.dev)):

```bash
python -m http.server 8765 --bind 127.0.0.1 --directory news-demo
```

Open `http://127.0.0.1:8765`. To regenerate its data, run `python -m tools.replay`. To run the tests, `python -m pytest -q`.

![Offline replay](./news-demo/preview.png)

## Limitations

*   The main app page (`static/index.html`) uses checked-in local CSS (`static/css/utilities.css` and `static/css/styles.css`) and system fonts, with no Tailwind CDN or Google Fonts requests.
*   Outbound RSS and optional article fetches use `src/services/safe_fetch.py`: scheme/port/host allowlist, a public-IP check on every resolved address, a connection pinned to those validated addresses (so DNS is not resolved a second time), TLS verification and `Host` bound to the URL hostname, per-hop redirect revalidation, a fetch deadline, and a streaming byte cap. It connects directly and ignores proxy environment variables; hosts that can only reach the internet through a proxy get no results. Compressed responses sent despite `Accept-Encoding: identity` are refused.
*   Google News URL decoding (`ENABLE_GNEWS_DECODER`) and publisher HTML fetching (`ENABLE_PUBLISHER_FETCH`) are **disabled by default** (fail-closed). `googlenewsdecoder` v0.1.2 does its own HTTP with no timeout or body cap and is not covered by the pinned transport.
*   Reworded copies of a story stay separate unless their URLs match. Identical normalized headlines with distinct URLs merge only when the headline is specific (at least 3 words, 15 characters, and not solely generic words), both items have parseable dates within 48 hours, and their non-placeholder snippets share at least 25% Jaccard token overlap (minimum 2 content tokens each); otherwise distinct cards are preserved.
*   Admission limits (5 distinct operations, 20 callers) are **per process**, not a distributed or server-wide rate limit; multiple processes multiply the limits, and ASGI/server queues before admission are outside these bounds.
*   Live security and performance have not been assessed; automated tests use simulated and local socket fixtures, not real servers. Server deployments still need network egress filtering: block outbound traffic from this service to internal ranges, including any publicly routable addresses that are internal to your network. One deadline per fetch covers DNS, connect, TLS, request, headers and body, and raw response bytes are capped. Stalled system lookups cannot be cancelled: at most eight can occupy daemon threads, and further lookups fail closed until a slot frees. Standalone URL validation and body parsing are outside the fetch deadline.

## Sample Mode

`python -m tools.sample_app` runs the real UI and API on invented data, offline. See [docs/demo](docs/demo/README.md).

## Getting Started

### Prerequisites

*   Python 3.11 or higher
*   A stable internet connection for real-time scraping

### Installation

1.  **Clone the repository**:
    ```bash
    git clone https://github.com/aniketqxp/simple-news-aggregator.git
    cd simple-news-aggregator
    ```

2.  **Initialize the environment**:
    ```bash
    python -m venv venv
    # Windows
    venv\Scripts\activate
    # macOS/Linux
    source venv/bin/activate
    ```

3.  **Install dependencies**:
    ```bash
    pip install -r requirements.txt
    ```

### Quick Start

Launch the server using the root entry point:

```bash
python main.py
```

The application will be available at `http://127.0.0.1:8000`.

## Project Structure

```text
├── src/
│   ├── api/            # API endpoints and route logic
│   ├── core/           # Configuration and application settings
│   ├── models/         # Pydantic schemas for data validation
│   ├── services/       # RSS fetching, URL decoding, and scraping logic
│   └── main.py         # Application core and static file orchestration
├── static/
│   ├── assets/         # UI screenshots and local placeholder art
│   ├── css/            # Custom application styles
│   ├── js/             # Frontend application logic
│   └── index.html      # Main HTML entry point
├── docs/               # Bounds, overload recovery, integration, and sample-mode reports
├── scripts/            # Basic check runner (check.py)
├── news-demo/          # Offline replay page, approved captures, and static candidates
├── tools/              # Replay data generator
├── tests/              # Pytest tests and synthetic RSS fixture
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── main.py             # Root entry point
└── README.md
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

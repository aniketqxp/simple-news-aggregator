# Feed: Real-Time News Aggregator

![Python Version](https://img.shields.io/badge/python-3.11%2B-blue?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110.0-009688?style=flat-square&logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green?style=flat-square)
![Build Status](https://img.shields.io/badge/build-passing-brightgreen?style=flat-square)

Feed is a high-performance news aggregation platform that delivers a consolidated, enriched viewing experience from multiple global sources. By integrating real-time RSS processing with advanced metadata extraction and URL resolution, Feed provides a clean, unified interface for information consumption without the clutter of traditional news portals.

![Application UI Interface](./static/assets/screenshots/ui_main.png)

*Screenshot from an earlier version: cards are now text-first and show no publisher images ([current renders](news-demo/NO-IMAGE.md)).*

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

*   **Parallel Enrichment**: Items are decoded and extracted on up to five worker threads.
*   **Deduplication with Attribution**: Stories are merged by normalised URL or headline before the result limit applies. Each merged publisher, link and date is kept in `also_reported_by`.
*   **Text Extraction**: `newspaper4k` provides a short snippet per article. Only successful extractions are cached.
*   **URL Resolution**: Google News redirect links are resolved to publisher URLs.
*   **No Remote Images**: The API returns no publisher image URLs, and the former image proxy has been removed.

## Offline Demo

A replay of the pipeline over invented data, with no network access:

```bash
python -m http.server 8765 --bind 127.0.0.1 --directory news-demo
```

Open `http://127.0.0.1:8765`. To regenerate its data, run `python -m tools.replay`. To run the tests, `python -m pytest -q`.

![Offline replay](./news-demo/preview.png)

## Limitations

*   The main app page still loads Tailwind and fonts from public CDNs. Only the offline demo is self-contained.
*   Outbound RSS and optional article fetches use `src/services/safe_fetch.py`: scheme/port/host allowlist, a public-IP check on every resolved address, a connection pinned to those validated addresses (so DNS is not resolved a second time), TLS verification and `Host` bound to the URL hostname, per-hop redirect revalidation, a fetch deadline, and a streaming byte cap. It connects directly and ignores proxy environment variables; hosts that can only reach the internet through a proxy get no results. Compressed responses sent despite `Accept-Encoding: identity` are refused.
*   Google News URL decoding (`ENABLE_GNEWS_DECODER`) and publisher HTML fetching (`ENABLE_PUBLISHER_FETCH`) are **disabled by default** (fail-closed). `googlenewsdecoder` v0.1.2 does its own HTTP with no timeout or body cap and is not covered by the pinned transport.
*   Reworded copies of a story stay separate unless their URLs match; unrelated stories with identical headlines are merged.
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
├── news-demo/          # Offline replay page and preview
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

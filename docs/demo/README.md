# Sample-mode demo

*The screenshots here show the earlier card design; see [the current cards](../../news-demo/NO-IMAGE.md).*

The original UI and `/fetch-news` route over an invented RSS feed. Offline; not the live service.

```
python -m tools.sample_app        # http://127.0.0.1:8765
node tools/sample_capture.mjs     # optional: browser checks and screenshots (Node 22+, Chrome)
```

## Architecture

```
static/index.html + js/app.js        (CDN tags swapped for sample.css at serve time)
        |  GET /fetch-news
src/api/routes.py                     real
src/services/news_service.py          real: RSS parse, dedup, article cache
src/services/safe_fetch.bounded_get   real: URL policy, redirect and body checks
        |
pinned_get, resolver, URL decoder     FAKE: tests/fixtures/synthetic_feed.xml
```

The socket-level transport (pinning, TLS, deadlines) is replaced here, so this demo says
nothing about it; see `tests/test_pinned_transport.py` and `tests/test_transport_limits.py`.
Sample mode switches the publisher fetch and decoder paths on against local fakes to
exercise the cache. Both remain off by default in the live app.

## Observed with the fixture

| Measure | Value |
|---|---|
| Raw RSS items | 10 |
| Stories shown | 7 |
| Duplicates merged, with attribution kept | 3 |
| Article downloads (fake), first load | 7 (6 cached, 1 deliberate failure) |
| Additional downloads, second load | 1 (the failure is retried) |
| External browser requests | 0 |
| Page exceptions | 0 |
| Horizontal overflow at 1440 px and 390 px | none |

Loading, error and recovery by a new search were checked. The Retry button was not clicked.

## Screens

| Desktop | Mobile |
|---|---|
| ![Desktop](desktop.png) | ![Mobile](mobile.png) |

| Loading | Error |
|---|---|
| ![Loading](loading.png) | ![Error](error.png) |

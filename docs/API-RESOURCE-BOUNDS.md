# API resource bounds

Baseline: `dba0963` (verified bounded RSS transport). Measurements below use the actual FastAPI `/fetch-news` route in-process through `TestClient`, with publisher fetch and external decoding disabled. The RSS fetch function was replaced with a local fake returning `tests/fixtures/synthetic_feed.xml` after 0.5 seconds, or raising a synthetic error after the same delay. No publisher, DNS, TLS, or other network request was made. Each row is one run of 12 simultaneous callers, started with a barrier; distinct topics were `topic-0` through `topic-11`, and identical topics were `same`. Counts are observed, not throughput estimates.

| Scenario | Baseline calls / peak active | Baseline responses | Changed calls / peak active | Changed responses |
| --- | --- | --- | --- | --- |
| Distinct, success | 12 / 12 | 12 × 200 | 5 / 5 | 5 × 200, 7 × 502 |
| Identical, success | 12 / 12 | 12 × 200 | 1 / 1 | 12 × 200 |
| Distinct, failure | 12 / 12 | 12 × 502 | 5 / 5 | 12 × 502 |
| Identical, failure | 12 / 12 | 12 × 502 | 1 / 1 | 12 × 502 |

The change admits at most five distinct in-flight `(query, limit)` operations per Python process, and at most 20 callers including followers. Admission is non-blocking: excess work receives the existing 502 response. Identical concurrent requests share an operation; followers wait at most 20 seconds and receive independent copies. Completed or failed operations are removed, with no feed result or failure cache. Processing exceptions also release capacity. Default local-only item processing no longer starts a per-request thread pool. The existing 500-entry article LRU and its 30-minute lazy per-key expiry remain unchanged; publisher fetching is disabled in these measurements, so this cache does not grow. Expired entries can remain resident until accessed or evicted, but the entry count remains capped.

`python -m pytest -q tests/test_api_resource_bounds.py` runs four synchronized API tests with a synthetic blocked upstream: 12 distinct callers (five active, seven rejected), 12 identical failing callers (one upstream call), 23 identical callers (20 admitted, three rejected, one upstream call), and an unexpected parsing exception. They check release and subsequent recovery. `python -m pytest -q` reported **99 passed, 1 skipped, 9 warnings** on Python 3.10; the skip is the existing optional newspaper configuration test when newspaper4k is unavailable. The replay fixture's recorded test-function count was regenerated; the replay reader accepts existing UTF-8 BOMs.

These are per-process bounds, not a distributed or server-wide rate limit. Multiple server processes multiply the limits; ASGI/server queues and worker threads before admission are outside these bounds. Overload and upstream failure both use the existing 502 response. The fake isolates API coordination and does not revalidate the actual pinned transport, DNS, TLS, timeouts, wire limits, or production throughput. The existing transport regression tests ran in the full suite. Opt-in decoder and publisher modes were not load-tested; their existing risks and limits remain. No deployment or paid service was used.

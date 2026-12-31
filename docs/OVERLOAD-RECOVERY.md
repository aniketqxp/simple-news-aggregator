# Overload recovery

Built on `d1bedd8` (#812). Admission remains non-blocking and per process: at most five distinct in-flight operations and 20 callers, with identical `(query, limit)` requests sharing one operation. A rejected caller now gets HTTP 503 with `Retry-After: 5` (seconds). This is a bounded suggestion, not a guarantee that capacity will be free. An upstream failure, empty result, or follower timeout retains the existing 502 behavior; unexpected processing exceptions retain the existing 500 behavior. These limits do not bound queues before admission or aggregate across processes.

The frontend displays a busy message for 503 and offers a manual Retry. It accepts only positive integer retry delays up to 60 seconds for display and does not schedule a retry. Other HTTP failures and network failures have separate messages. Retry forces a new request even if a result was cached; superseded requests cannot overwrite the current view. Existing network restrictions and disabled-by-default publisher fetching and decoder are unchanged.

## Verification

`python -m pytest -q tests/test_api_resource_bounds.py`: 4 passed. These tests call the actual FastAPI `/fetch-news` route through TestClient, replacing only the RSS fetch with a controlled in-process fake and disabling publisher fetch and decoding:

- Twelve concurrent distinct queries held upstream: five upstream calls active, five 200 responses and seven 503 responses, each with `Retry-After: 5`; a subsequent request succeeds.
- Twenty-three identical callers held upstream: one upstream call, 20 responses of 200 and three 503 responses with the same header.
- Twelve identical callers share one synthetic upstream failure: all receive 502 without `Retry-After`; a subsequent request succeeds.
- An unexpected parsing failure returns 500 and releases capacity for a subsequent successful request.

`python -m pytest -q`: 99 passed, 1 skipped, 9 warnings. `node --check static/js/app.js` and `git diff --check` passed. The synthetic tests do not measure production throughput or revalidate live DNS, TLS, or remote publisher behavior; no external request, paid service, or deployment was used. The prior [resource-bounds report](API-RESOURCE-BOUNDS.md) describes historical measurements at its own baseline, including the old 502 admission response.

An installed headless Chrome was driven through the DevTools Protocol against a local Uvicorn server and the actual route. Five distinct requests were held at a synthetic upstream; the UI displayed the busy message and five-second advice. After six seconds it had made only one UI request. Releasing the upstream and clicking Retry issued a second request and rendered the synthetic story. Navigating to Business and back to cached AI restored the story with three total UI requests. Browser request interception blocked every non-local URL before navigation; the upstream was replaced in-process. This was a local browser check, not a live upstream test.

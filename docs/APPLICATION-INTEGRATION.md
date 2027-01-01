# Application integration

This local merge joins UI/replay source `31b119d` and backend reliability `6a3bf17`, whose common ancestor is `b2a8f09`. It brings the text-first no-image cards and offline sample mode together with the bounded API and manual overload recovery. The separate frozen static candidate at `fa7e1c7` and the main worktree were not modified.

The only textual conflict was the generated `news-demo/replay.js` test-function count. Regenerating the offline replay resolved it to 68 for the combined test tree. The overlapping application HTML and JavaScript merged automatically; review confirmed the no-image card layout, cached-topic error recovery, 503 message, forced manual retry and superseded-request guard coexist. The script cache version was incremented to deliver the integrated JavaScript to browsers that cached the earlier UI version.

## Observed checks

- `python -m pytest -q tests/test_api_resource_bounds.py tests/test_sample_app.py tests/test_pipeline.py`: 21 passed, 1 skipped, 9 warnings. These exercise real route admission, shared requests, upstream failure and recovery, plus the sample application and feed pipeline with synthetic data. The sample mode explicitly enables its decoder and publisher paths only under local mocks; production defaults are unchanged.
- `node --check static/js/app.js` and Git whitespace checks passed.
- An installed headless Chrome accessed a local Uvicorn server and the merged real UI and `/fetch-news` route. Five distinct requests were held in a synthetic RSS fetch, with publisher fetch and decoding disabled. The UI displayed the busy message and five-second advice; after six seconds there was still only one UI request. Releasing the synthetic upstream and clicking Retry made a second request and displayed one text-first card with its title and accent and no card image. Navigating to Business and back to cached AI worked, with three total UI requests. CDP interception blocked non-loopback browser requests before navigation. The server and browser were stopped after the check.

The browser smoke used a temporary machine-specific harness; it is not a portable automated browser regression test. The checks did not contact a live upstream or deploy the application. Bounds are per process and do not cover queues before admission.

## Repeatable local regression

Run `python -m tools.overload_regression` after installing `requirements.txt`, with Node 22+ and Chrome or Chromium installed. Set `CHROME` to the browser executable if it is not in a supported default location. The harness starts the actual app on an ephemeral loopback port, replaces its feed fetch with an in-process synthetic feed, and holds five distinct requests to exercise real admission. It blocks off-origin browser requests and supplies the blocked Tailwind CDN's configuration holder. It checks the UI's 503 message and Retry-After, waits more than five seconds to detect automatic retry, then releases the feed and verifies a manual Retry renders a synthetic story. No live news requests are made.

# Feed (News Aggregator)

Collects Google News stories, resolves their links, groups duplicates and shows them in one page, with an interface for AI tools.

## Run and check

- Run: `uvicorn main:app` after installing `requirements.txt`. See `README.md`.
- Check: `python scripts/check.py`. It runs the tests (no network needed) and opens the demo pages. Work joins only if nothing here that passes today stops passing.
- Optional integrated retry regression: `python -m tools.overload_regression` (requires `requirements.txt`, Node 22+, and Chrome or Chromium; set `CHROME` if needed).

## Where things live

- Current version: this public repo. Every task starts from it, and finished work goes straight into it.
- Old unsorted changes: kept privately by the owner, not in this repo.
- Data: No stored data.

## Decisions

- 2026-12-31: `news-demo/static-candidate-v2/` is the newest static demo, waiting for the owner's approval to publish. `static-candidate/` is the approved one before it.
- 2026-12-31: Cards show text first and no publisher images.

## Tried, not kept

- The first static preview and three design pitches: the preview is in a leftovers branch, the pitches are in `.art-director/`.

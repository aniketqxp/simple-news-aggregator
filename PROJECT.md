# Feed (News Aggregator)

Collects Google News stories, resolves their links, groups duplicates and shows them in one page, with an interface for AI tools.

## Run and check

- Run: `uvicorn main:app` after installing `requirements.txt`. See `README.md`.
- Check: `python scripts/check.py`. It runs the tests (no network needed) and opens the demo pages. Work joins only if nothing here that passes today stops passing.

## Where things live

- Current version: the private repo `aniketqxp/simple-news-aggregator-private`. Every task starts from it and ends in it.
- Public copy: `aniketqxp/simple-news-aggregator`. It changes only when the owner asks for it.
- Old unsorted changes: branches named `leftovers/<date>` in the private repo. Lines of work that never joined: `before-<date>/*`.
- Data: No stored data.

## Decisions

- 2026-12-31: `news-demo/static-candidate-v2/` is the newest static demo, waiting for the owner's approval to publish. `static-candidate/` is the approved one before it.
- 2026-12-31: Cards show text first and no publisher images.

## Tried, not kept

- The first static preview and three design pitches: the preview is in a leftovers branch, the pitches are in `.art-director/`.

# Static release candidate v2 (awaiting approval; private manifest, keep outside the deploy root)

- Deploy root: `news-demo/static-candidate-v2/` (exactly the seven files below)
- UI and replay base: `31b119d77aec3cd46a71e87b32635101b48e5577`, via the approved candidate `91268a05c7d402f8f8f5b0aa5180e145fb6396c0` (`static-candidate/`, left unchanged)
- Overload behaviour and figures: `6a3bf17` (includes `d1bedd8`)
- Status: local commit only. Not uploaded, pushed, deployed or promoted.

`6a3bf17` is not a descendant of `31b119d`; both build on `b2a8f09`. The page draws its original UI and replay from one line and its overload figures from the other. This commit does not merge the two.

## SHA-256 and SHA-1 (committed bytes)

| File (relative to deploy root) | Change | Bytes | SHA-256 | SHA-1 |
|---|---|---|---|---|
| `index.html` | changed | 12805 | `1f6e7d2881c1303f9e7fed687f054b235c7603749e84b43e82ccc6ce7c728c70` | `4d0c0774f28885bfdb95848878c834bf274ce9b1` |
| `css/styles.css` | unchanged | 5604 | `ce68e7a8bbcde17e7899b4933f196d16248222426bc80fc769b614b30697fa9e` | `2a2bc7c254d070357defc5e7f798645bfb2bc9b3` |
| `css/sample.css` | unchanged | 4878 | `44f1f1774997f658bbe3b36e87de6a9f2313364a9c2149390c68ccf7b693530b` | `b356d90affd1743c929018c9ad9d5fff58db59be` |
| `css/preview.css` | changed | 1746 | `2730b0633fba1bbf9fa0fcbd385398e686638332f788d03f47a1acc9f115cc62` | `8e03240098a27e3e09323f7d7f2259a8b2daa816` |
| `js/app.js` | changed | 14563 | `c23a4e5f83042b41a7517702a2ad41b09af9ba0611560c8d3f196e8e84bcfb29` | `5c61787c37ae6bbead8a6d2b92ad21c532391752` |
| `js/replay.js` | unchanged | 4680 | `cd184b88f1b4072d86c9b7fe312969cb1cb56e5e9fe7657503aa0552b49bb334` | `f32cfc4d9e8cde72bfe099124876dff05ae04b8d` |
| `LICENSE` | unchanged | 1070 | `9e256de1ae8b45f89f5560c3c51d7efba71b6d47632bd1a9253716117b30e4b9` | `d5d406736eb63bdb748ddf0a78aca4ab116c4822` |

## What changed

- New "Bounded work, explicit recovery" section: request path, limits (5 distinct operations and 20 callers per process), coalescing, 503 with `Retry-After: 5`, synthetic test table and scope limits.
- Searching `busy` shows a labelled, simulated 503 with manual Retry. It enforces no limit and sends nothing. "Try it" text mentions it.
- Existing UI, narrative, branding, author name and sample data are retained.

## Evidence

- On 2026-12-31, `tests/test_api_resource_bounds.py` was run from an export of `6a3bf17`: 4 passed, 9 warnings. Upstream was faked in process.
- The full-suite result recorded in that commit's `docs/OVERLOAD-RECOVERY.md` (99 passed, 1 skipped) was not rerun.

## Local verification

- Loopback server: `/` and all seven files returned 200 with matching bytes; a missing path returned 404.
- Headless Chrome, other hosts blocked, 1440x900 and 390x844: 7 cards; `busy` stays until Retry (checked after 6 s) then recovers; `flaky` recovers; `error` persists; `slow` loads; 5-result option; "How it works" anchor; no horizontal overflow; 0 external requests; no page or console errors.
- Screenshots (outside the deploy root): `news-demo/static-v2-desktop.png` (full page), `news-demo/static-v2-desktop-busy.png`.

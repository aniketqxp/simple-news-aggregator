# Static release candidate (private manifest, keep outside the deploy root)

- Source base: `31b119d77aec3cd46a71e87b32635101b48e5577`
- Previous candidate: `24bc7ae089e5d2d83d3167b547f13b28889f7278`
- Deploy root: `news-demo/static-candidate/` (exactly the seven files below)
- Status: local commit only. Not pushed, published or deployed.

## SHA-256 (committed bytes)

| File (relative to deploy root) | Bytes | SHA-256 |
|---|---|---|
| `index.html` | 10194 | `e36452641b89846fcec2fd1cd13d637f01ad83be18fe5c4a112af1f52b9f3663` |
| `css/styles.css` | 5604 | `ce68e7a8bbcde17e7899b4933f196d16248222426bc80fc769b614b30697fa9e` |
| `css/sample.css` | 4878 | `44f1f1774997f658bbe3b36e87de6a9f2313364a9c2149390c68ccf7b693530b` |
| `css/preview.css` | 955 | `917e49b220dd6fd8f63373e998adb4f25d0d2461d9f71e03a18dbc4f988f6375` |
| `js/app.js` | 13939 | `030191394194abedfc97e60dab4f4a43fb40342c021d4ee9457ff1ca43847cc7` |
| `js/replay.js` | 4680 | `cd184b88f1b4072d86c9b7fe312969cb1cb56e5e9fe7657503aa0552b49bb334` |
| `LICENSE` | 1070 | `9e256de1ae8b45f89f5560c3c51d7efba71b6d47632bd1a9253716117b30e4b9` |

## Changes since the previous candidate

- Search, refresh, warning, chevron and spinner-arc paths replaced with newly written basic SVG shapes (`index.html`, `js/app.js`). This closes the earlier icon-provenance item. The logo mark and favicon (plain rectangles) are unchanged.
- Added `LICENSE`, the repository's MIT license, taken from the committed blob.
- Author name, scripts' behaviour and sample content unchanged. `css/` and `js/replay.js` are byte-identical to before.

## Checks

- Headless Chrome over loopback, other hosts blocked, at 1440x900 and 390x844: 7 cards; refresh spins and reloads; `slow` shows the spinner then 7 cards; `flaky` shows the warning and Retry recovers; the dropdown opens and selecting 5 shows 5 cards; no horizontal overflow; 0 external requests; no page or console errors.
- Screenshots of the open dropdown (desktop), error and loading states (mobile) were inspected.
- No `<path>` elements remain in `index.html` or `js/app.js`. No image or font files; system fonts only.
- Carried over from the previous candidate's static inspection: no external publisher URLs, credentials, email addresses or local paths; stories and publishers are invented.
- The author's name appears in the footer and `LICENSE`; kept as requested.

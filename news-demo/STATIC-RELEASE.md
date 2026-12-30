# Static release candidate (private manifest, keep outside the deploy root)

- Base: `31b119d77aec3cd46a71e87b32635101b48e5577`
- Deploy root: `news-demo/static-candidate/` (exactly the six files below)
- Source: untracked `news-demo/` in the managed worktree `news-aggregator-s-80960a`, copied byte for byte
- Status: local commit only. Not pushed or deployed. No rerender, code change or test run.

## SHA-256

| File (relative to deploy root) | Bytes | SHA-256 |
|---|---|---|
| `index.html` | 10284 | `ace99ff79dbec85eeb6d684d1a97fa80fc35e631b4705047e2f0501a4013b10a` |
| `css/styles.css` | 5604 | `ce68e7a8bbcde17e7899b4933f196d16248222426bc80fc769b614b30697fa9e` |
| `css/sample.css` | 4878 | `44f1f1774997f658bbe3b36e87de6a9f2313364a9c2149390c68ccf7b693530b` |
| `css/preview.css` | 955 | `917e49b220dd6fd8f63373e998adb4f25d0d2461d9f71e03a18dbc4f988f6375` |
| `js/app.js` | 13929 | `0ffbc40445031e98dbadea3f1d720bfc3c7e6e1e30475f462fc4844f307d474f` |
| `js/replay.js` | 4680 | `cd184b88f1b4072d86c9b7fe312969cb1cb56e5e9fe7657503aa0552b49bb334` |

## Checks (static source inspection)

- Copies match the source files byte for byte (`cmp`).
- No external publisher URLs found. The only `http` strings are the SVG XML namespace. No `url()`, `@import`, `@font-face`, `fetch`, XHR or WebSocket matches.
- `js/app.js` keeps `<img>` templates, but replay `link`, `logo` and `thumbnail` values are empty.
- Replay stories and publishers are invented. No credential, email or local-path matches.
- The footer names the author ("Built by Aniket Shinde"). Confirm this before publishing.
- No image or font files. Fonts are system fonts; the logo mark is inline SVG.
- Project code is MIT (`LICENSE` at repository root).
- Open item: several inline icon paths and the spinner look like Heroicons / Tailwind examples (both MIT). This is recognition only, not verified, and the deploy root carries no third-party notice.
- Browser results in the source `STATIC-PREVIEW.md` come from the earlier run and were not repeated here.

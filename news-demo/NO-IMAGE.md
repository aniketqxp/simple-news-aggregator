# Feed cards without images

Publisher thumbnails are disabled by the safe-fetch safeguards, so the card is
designed as a text card instead of an empty picture frame.

![Desktop, 1440x900](no-image-desktop.png)

![Phone, 390x844](no-image-mobile.png)

## Card

- Accent strip, publisher (with the existing `+N more` count), headline, excerpt, date.
- The excerpt is always visible. It is left out when it is empty, the placeholder
  text, or starts by repeating the headline.
- "Also reported by" lists other source names from `also_reported_by`.
- An image appears only if `thumbnail` is a same-origin path. The API currently
  returns none, so publisher images are not requested.
- Also fixed: switching to a cached topic after an error left the error on screen.

## Checked

Headless Chrome, sample mode, invented fixture, at both sizes:

| Check | Result |
| --- | --- |
| Cards / horizontal overflow | 7 / none |
| Loading shown, then cleared | yes |
| `flaky` search: error, then **Retry** button loads cards | yes |
| Error, then cached topic: error cleared | yes |
| Local image renders; off-origin URL ignored | yes |
| Requests outside the sample server / page exceptions | 0 / 0 |

Loading and error states were checked in the page, not captured as images.
The live app (Tailwind from a CDN, real feed) was not rendered. Excerpts in the
captures are fixture text; real feeds may often have no useful excerpt.

## Reproduce

    python -m tools.sample_app
    node tools/sample_capture.mjs    # second terminal; rewrites the two PNGs

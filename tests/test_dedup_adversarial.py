"""Authored adversarial development set for conservative deduplication."""
import pytest

from src.services import news_service as ns


def _item(
    title: str,
    link: str,
    source: str,
    pub_date: str = "",
    snippet: str = "Click to read the full story.",
) -> dict:
    return {
        "title": title,
        "link": link,
        "source": source,
        "pubDate": pub_date,
        "logo": "/assets/publisher.svg",
        "thumbnail": "",
        "snippet": snippet,
        "also_reported_by": [],
    }


def _dedup(items: list[dict]) -> list[dict]:
    deduper = ns._Deduper()
    for it in items:
        deduper.add(it)
    return deduper.items


# 1. Canonical URL duplicates (always merge regardless of title/date/snippet)
def test_canonical_url_duplicates_always_merge():
    items = [
        _item(
            "Breaking news",
            "https://Ledger.Example:443/story/42/?b=2&a=1&utm_source=rss&fbclid=abc#section",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Original article text about harbor ferry maintenance.",
        ),
        _item(
            "Completely revised headline",
            "https://ledger.example/story/42?a=1&b=2&gclid=xyz",
            "Example Ledger",
            "Wed, 18 Feb 2026 09:00:00 GMT",
            "Click to read the full story.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 1
    assert len(out[0]["also_reported_by"]) == 1
    assert out[0]["also_reported_by"][0]["link"] == items[1]["link"]


# 2. Same-headline, same-story corroborated evidence (should merge)
def test_corroborated_same_headline_same_story_merges():
    items = [
        _item(
            "Harbor Transit opens electric bus depot - Example Ledger",
            "https://ledger.example/bus-depot",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Harbor Transit opened its electric bus depot on Monday with 40 charging bays.",
        ),
        _item(
            "Harbor Transit Opens Electric Bus Depot! - Sample Wire",
            "https://wire.example/harbor-bus-depot",
            "Sample Wire",
            "Mon, 05 Jan 2026 14:30:00 GMT",
            "Harbor Transit opened an electric bus depot featuring 40 charging bays on Monday.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 1
    assert [r["source"] for r in out[0]["also_reported_by"]] == ["Sample Wire"]


# 3. Generic same headlines (must NOT merge by title alone)
@pytest.mark.parametrize(
    "headline",
    [
        "Breaking news",
        "Morning brief",
        "Live updates",
        "Quarterly results",
        "Weekly market wrap up",
    ],
)
def test_generic_same_headlines_stay_separate(headline: str):
    items = [
        _item(
            f"{headline} - Example Ledger",
            "https://ledger.example/post-1",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Summary covering transit schedules, power rates, and municipal budgets.",
        ),
        _item(
            f"{headline} - Sample Wire",
            "https://wire.example/post-2",
            "Sample Wire",
            "Mon, 05 Jan 2026 09:00:00 GMT",
            "Summary covering transit schedules, power rates, and municipal budgets.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 2
    assert all(not r["also_reported_by"] for r in out)


# 4. Same specific headline, unrelated contexts (must NOT merge)
def test_same_headline_unrelated_contexts_stay_separate():
    items = [
        _item(
            "City council approves annual budget plan - Example Ledger",
            "https://ledger.example/riverdale-budget",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Riverdale legislators voted 5-2 to fund water main replacement across north district.",
        ),
        _item(
            "City council approves annual budget plan - Sample Wire",
            "https://wire.example/oakwood-budget",
            "Sample Wire",
            "Mon, 05 Jan 2026 09:30:00 GMT",
            "Oakwood aldermen authorized playground renovations and three new library branches.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 2


# 5. Distinct stories on different dates (must NOT merge)
def test_same_headline_different_dates_stay_separate():
    items = [
        _item(
            "Harbor ferry winter timetable published - Example Ledger",
            "https://ledger.example/ferry-jan",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Harbor ferry winter timetable lists hourly weekday sailings from pier four.",
        ),
        _item(
            "Harbor ferry winter timetable published - Sample Wire",
            "https://wire.example/ferry-feb",
            "Sample Wire",
            "Mon, 02 Feb 2026 08:00:00 GMT",
            "Harbor ferry winter timetable lists hourly weekday sailings from pier four.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 2


# 6. Insufficient metadata (missing date or placeholder snippet) preserves distinct cards
def test_insufficient_metadata_preserves_distinct_cards():
    no_date = _dedup([
        _item(
            "Harbor Transit opens electric bus depot - Example Ledger",
            "https://ledger.example/a",
            "Example Ledger",
            "",
            "Harbor Transit opened its electric bus depot on Monday with 40 charging bays.",
        ),
        _item(
            "Harbor Transit opens electric bus depot - Sample Wire",
            "https://wire.example/b",
            "Sample Wire",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Harbor Transit opened its electric bus depot on Monday with 40 charging bays.",
        ),
    ])
    assert len(no_date) == 2

    no_snippet = _dedup([
        _item(
            "Harbor Transit opens electric bus depot - Example Ledger",
            "https://ledger.example/a",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Click to read the full story.",
        ),
        _item(
            "Harbor Transit opens electric bus depot - Sample Wire",
            "https://wire.example/b",
            "Sample Wire",
            "Mon, 05 Jan 2026 09:00:00 GMT",
            "Click to read the full story.",
        ),
    ])
    assert len(no_snippet) == 2


# 7. Multi-context bucket: item C corroborates B even after A kept same headline
def test_multiple_distinct_contexts_sharing_title_route_to_matching_story():
    items = [
        _item(
            "City council approves annual budget plan - Example Ledger",
            "https://ledger.example/riverdale-budget",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            "Riverdale legislators voted 5-2 to fund water main replacement across north district.",
        ),
        _item(
            "City council approves annual budget plan - Sample Wire",
            "https://wire.example/oakwood-budget",
            "Sample Wire",
            "Mon, 05 Jan 2026 09:00:00 GMT",
            "Oakwood aldermen authorized playground renovations and three new library branches.",
        ),
        _item(
            "City council approves annual budget plan - Fixture Times",
            "https://times.example/oakwood-library-budget",
            "Fixture Times",
            "Mon, 05 Jan 2026 11:00:00 GMT",
            "Oakwood aldermen approved playground renovations and three new library branches today.",
        ),
    ]
    out = _dedup(items)
    assert len(out) == 2
    assert out[0]["also_reported_by"] == []
    assert [r["source"] for r in out[1]["also_reported_by"]] == ["Fixture Times"]


# 8. Date parsing robustness: extreme timezone-aware dates and malformed text fail closed
@pytest.mark.parametrize(
    "raw",
    [
        "0001-01-01T00:00:00+05:00",
        "9999-12-31T23:59:59-05:00",
        "Fri, 31 Dec 9999 23:59:59 -0500",
        "not a real date at all",
        "Yesterday around noon",
        "2026-13-45T99:00:00Z",
        "",
    ],
)
def test_parse_pub_date_fails_closed_on_malformed_or_extreme_dates(raw: str):
    assert ns._parse_pub_date(raw) is None


def test_parse_pub_date_handles_valid_timezone_aware_dates():
    dt = ns._parse_pub_date("Mon, 05 Jan 2026 10:30:00 +0200")
    assert dt is not None
    assert dt.year == 2026 and dt.month == 1 and dt.day == 5
    assert dt.hour == 8 and dt.minute == 30 and dt.utcoffset().total_seconds() == 0

    dt_iso = ns._parse_pub_date("2026-01-05T10:30:00-05:00")
    assert dt_iso is not None
    assert dt_iso.hour == 15 and dt_iso.minute == 30 and dt_iso.utcoffset().total_seconds() == 0


# 9. Placeholder boilerplate variants never serve as snippet corroboration
@pytest.mark.parametrize(
    "snippet_a,snippet_b",
    [
        ("Click to read the full story.", "click to read the full story"),
        ("  CLICK   to read, the full story!!  ", "Click to read the full story..."),
        ("Click to read the full story —", "Click to read the full story."),
    ],
)
def test_placeholder_snippet_variants_never_corroborate(snippet_a: str, snippet_b: str):
    out = _dedup([
        _item(
            "Harbor Transit opens electric bus depot - Example Ledger",
            "https://ledger.example/a",
            "Example Ledger",
            "Mon, 05 Jan 2026 08:00:00 GMT",
            snippet_a,
        ),
        _item(
            "Harbor Transit opens electric bus depot - Sample Wire",
            "https://wire.example/b",
            "Sample Wire",
            "Mon, 05 Jan 2026 09:00:00 GMT",
            snippet_b,
        ),
    ])
    assert len(out) == 2


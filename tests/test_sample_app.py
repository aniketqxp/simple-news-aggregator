"""Sample mode serves the real pipeline offline; conftest blocks any network."""
from fastapi.testclient import TestClient

from tools.sample_app import sample_app


def test_sample_api_dedupes_attributes_and_caches():
    with sample_app() as app:
        client = TestClient(app)
        first = client.get("/fetch-news", params={"q": "AI"}).json()
        downloads = client.get("/sample-metrics").json()["article_downloads"]
        assert client.get("/fetch-news", params={"q": "AI"}).json() == first
        again = client.get("/sample-metrics").json()["article_downloads"]
    merged = sum(len(item["also_reported_by"]) for item in first)
    assert (len(first), merged) == (7, 3)
    assert {item["thumbnail"] for item in first} == {""}
    assert again - downloads == 1  # only the failed extraction is retried


def test_sample_page_is_labelled_self_contained_and_reports_errors():
    with sample_app() as app:
        client = TestClient(app)
        page = client.get("/")
        assert client.get("/fetch-news", params={"q": "error"}).status_code == 502
        retried = [client.get("/fetch-news", params={"q": "flaky"}).status_code for _ in range(2)]
        assert retried == [502, 200]
        assert client.get("/js/app.js").status_code == 200
    assert "Sample mode" in page.text
    assert "cdn.tailwindcss.com" not in page.text and "fonts.g" not in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]

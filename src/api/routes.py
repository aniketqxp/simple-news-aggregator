from fastapi import APIRouter, Query, HTTPException
from typing import List

from src.models.news import NewsItem, HealthStatus
from src.services.news_service import NewsServiceBusy, NewsUpstreamError, fetch_news_results

router = APIRouter()

@router.get("/health", response_model=HealthStatus)
def health_check():
    """Lightweight health-check for deployment platforms."""
    return {"status": "ok"}


@router.get("/fetch-news", response_model=List[NewsItem])
def fetch_news(q: str = Query(..., max_length=200, description="Search query")):
    """Fetch and return news articles for the given query."""
    normalized_query = " ".join(q.split())
    if not normalized_query:
        raise HTTPException(status_code=422, detail="Search query must not be blank.")
    try:
        return fetch_news_results(normalized_query)
    except NewsServiceBusy:
        raise HTTPException(
            status_code=503, detail="News service is busy. Please try again shortly.",
            headers={"Retry-After": "5"},
        ) from None
    except NewsUpstreamError:
        raise HTTPException(
            status_code=502, detail="Failed to fetch news from upstream source.",
        ) from None

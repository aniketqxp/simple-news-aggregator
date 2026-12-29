from pydantic import BaseModel, Field
from typing import List, Optional

class Attribution(BaseModel):
    source: str
    link: str
    pubDate: str

class NewsItem(BaseModel):
    title: str = Field(..., example="Breaking News Story")
    link: str = Field(..., example="https://example.com/story")
    pubDate: str = Field(..., example="2023-10-27T10:00:00Z")
    source: str = Field(..., example="Real News Network")
    logo: str = Field(..., example="https://example.com/logo.png")
    thumbnail: Optional[str] = Field(None, example="https://example.com/thumb.jpg")
    snippet: Optional[str] = Field(None, example="Here is a brief summary...")
    also_reported_by: List[Attribution] = Field(default_factory=list)

class HealthStatus(BaseModel):
    status: str = Field("ok", example="ok")

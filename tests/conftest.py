"""Tests never reach the real internet. Per-stock headline searches answer with nothing unless a test replaces them."""
import pytest

from dashboard.sources import trending


@pytest.fixture(autouse=True)
def no_live_headline_searches(monkeypatch):
    async def google(client, symbol, company=None):
        return b"<rss><channel></channel></rss>"

    async def finnhub(client, symbol, token, today, days=3):
        return []

    monkeypatch.setattr(trending, "fetch_google_news", google)
    monkeypatch.setattr(trending, "fetch_finnhub_news", finnhub)

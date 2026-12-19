"""FRED: the official API when FRED_API_KEY is set, a clear message when the keyless CSV is refused."""
import asyncio

import httpx
import pytest

from dashboard.sources import fred
from tests import fakes


def run(coro):
    return asyncio.run(coro)


def test_api_used_when_key_set(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "k123")
    monkeypatch.setattr(fred, "API_MIN_GAP", 0)
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return fakes.handler(request)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred.fetch_series(c, "DGS10", "2026-01-01")

    obs = run(go())
    assert seen == ["api.stlouisfed.org"]
    assert obs and all(d >= "2026-01-01" for d, _ in obs)
    assert all(isinstance(v, float) for _, v in obs)  # "." holidays dropped


def test_api_error_never_shows_key(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "secret-key-xyz")
    monkeypatch.setattr(fred, "API_MIN_GAP", 0)

    def handler(request):
        return httpx.Response(400, json={"error_code": 400, "error_message": "Bad Request.  The value for variable api_key is not registered."})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred.fetch_series(c, "DGS10", "2026-01-01")

    with pytest.raises(RuntimeError) as e:
        run(go())
    assert "secret-key-xyz" not in str(e.value) and "400" in str(e.value)


def test_api_retries_429(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "k")
    monkeypatch.setattr(fred, "API_MIN_GAP", 0)
    calls = []

    async def no_sleep(_):
        return None

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={}) if len(calls) == 1 else fakes.handler(request)

    async def go():
        monkeypatch.setattr(fred.asyncio, "sleep", no_sleep)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred.fetch_series(c, "DGS10", "2026-01-01")

    assert run(go()) and len(calls) == 2


def test_keyless_csv_403_says_what_to_do(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)

    def handler(request):
        return httpx.Response(403, html="<html>Access Denied</html>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred.fetch_series(c, "DGS10", "2026-01-01")

    with pytest.raises(RuntimeError, match="FRED_API_KEY"):
        run(go())

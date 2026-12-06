import asyncio
from types import SimpleNamespace

import pytest

from ecoreason_api import providers
from ecoreason_api.providers import CachedProvider, LocalTTLCache, ProviderUnavailable
from ecoreason_api.settings import Settings


def test_cache_capacity_and_expiry(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(providers, "time", SimpleNamespace(monotonic=lambda: clock.now))
    cache = LocalTTLCache[int](Settings(cache_ttl_seconds=2, cache_max_entries=2))
    cache.put("a", 0)
    cache.put("b", 1)
    assert cache.get("a") == 0
    cache.put("c", 2)
    assert cache.get("b") is None

    clock.now = 2
    assert cache.get("a") is None
    assert cache.get("c") is None


def test_provider_fetches_are_bounded_and_cached():
    class ControlledProvider:
        def __init__(self):
            self.calls: list[str] = []
            self.active = 0
            self.peak = 0

        async def fetch(self, key: str) -> str:
            self.calls.append(key)
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0)
            self.active -= 1
            return key.upper()

    async def exercise():
        upstream = ControlledProvider()
        provider = CachedProvider(upstream, Settings(provider_concurrency=2))
        keys = ["a", "b", "c", "a"]
        assert await asyncio.gather(*(provider.fetch(key) for key in keys)) == ["A", "B", "C", "A"]
        assert upstream.calls == ["a", "b", "c"]
        assert upstream.peak == 2

    asyncio.run(exercise())


def test_provider_timeouts_and_failures_are_retryable():
    class FlakyProvider:
        attempts = 0

        async def fetch(self, key: str) -> str:
            self.attempts += 1
            if self.attempts == 1:
                await asyncio.Event().wait()
            if self.attempts == 2:
                raise ProviderUnavailable("Upstream unavailable.")
            return key

    async def exercise():
        upstream = FlakyProvider()
        provider = CachedProvider(upstream, Settings(provider_timeout_seconds=0.01))
        with pytest.raises(ProviderUnavailable, match="timed out"):
            await provider.fetch("same")
        with pytest.raises(ProviderUnavailable, match="Upstream unavailable"):
            await provider.fetch("same")
        assert await provider.fetch("same") == "same"
        assert await provider.fetch("same") == "same"
        assert upstream.attempts == 3

    asyncio.run(exercise())

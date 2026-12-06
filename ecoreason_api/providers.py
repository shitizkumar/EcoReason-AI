import asyncio
import time
from collections import OrderedDict
from typing import Generic, Protocol, TypeVar

from ecoreason_api.settings import Settings

Result = TypeVar("Result")
Output = TypeVar("Output", covariant=True)


class Provider(Protocol[Output]):
    async def fetch(self, key: str) -> Output: ...


class ProviderUnavailable(RuntimeError):
    """Adapters raise this for expected upstream failures."""


class LocalTTLCache(Generic[Result]):
    """Process-local cache for validated provider results."""

    def __init__(self, settings: Settings) -> None:
        self._ttl = settings.cache_ttl_seconds
        self._capacity = settings.cache_max_entries
        self._entries: OrderedDict[str, tuple[float, Result]] = OrderedDict()

    def get(self, key: str) -> Result | None:
        entry = self._entries.pop(key, None)
        if entry is None or entry[0] <= time.monotonic():
            return None
        self._entries[key] = entry
        return entry[1]

    def put(self, key: str, result: Result) -> None:
        self._entries.pop(key, None)
        self._entries[key] = (time.monotonic() + self._ttl, result)
        if len(self._entries) > self._capacity:
            self._entries.popitem(last=False)


class CachedProvider(Generic[Result]):
    """Scope one instance to a provider and an async application lifecycle."""

    def __init__(self, provider: Provider[Result], settings: Settings) -> None:
        self._provider = provider
        self._cache = LocalTTLCache[Result](settings)
        self._slots = asyncio.Semaphore(settings.provider_concurrency)
        self._timeout = settings.provider_timeout_seconds

    async def fetch(self, key: str) -> Result:
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        try:
            async with asyncio.timeout(self._timeout):
                async with self._slots:
                    cached = self._cache.get(key)
                    if cached is not None:
                        return cached
                    result = await self._provider.fetch(key)
                    self._cache.put(key, result)
                    return result
        except TimeoutError as exc:
            raise ProviderUnavailable("Provider request timed out.") from exc

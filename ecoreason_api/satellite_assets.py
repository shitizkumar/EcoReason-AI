import asyncio
import io
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
from anyio import from_thread
from pydantic import AwareDatetime, BaseModel, Field, SecretStr

from ecoreason_api.providers import LocalTTLCache
from ecoreason_api.settings import Settings
from ecoreason_api.upstream import UpstreamFailure, UpstreamJSON, _retry_delay

PC_TOKEN_ROOT = "https://planetarycomputer.microsoft.com/api/sas/v1/token"
ASSET_HOST = re.compile(r"sentinel2l2a(?:\d{2})?\.blob\.core\.windows\.net")
TILE_PATH = re.compile(r"/sentinel2-l2/[A-Za-z0-9._/-]+")
CONTENT_RANGE = re.compile(r"bytes (\d{1,10})-(\d{1,10})/(\d{1,10})")
BLOCK_BYTES = 131_072


def approved_asset(url: str) -> bool:
    parsed = urlsplit(url)
    return bool(
        parsed.scheme == "https" and ASSET_HOST.fullmatch(parsed.netloc)
        and TILE_PATH.fullmatch(parsed.path) and not parsed.query and not parsed.fragment
        and not {".", ".."}.intersection(parsed.path.split("/"))
    )


class AssetTokenTransport(httpx.AsyncBaseTransport):
    """Attach SAS below HTTPX's public request logger, only on the approved Blob host."""

    def __init__(self, transport: httpx.AsyncBaseTransport):
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        token = request.extensions.get("pc_sas")
        if token is not None:
            if not approved_asset(str(request.url)):
                raise UpstreamFailure("invalid_output", "Unapproved satellite asset.")
            request = httpx.Request(
                request.method, request.url.copy_with(query=token),
                headers=request.headers, stream=request.stream,
                extensions={key: value for key, value in request.extensions.items() if key != "pc_sas"},
            )
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()


class SASToken(BaseModel):
    expires: AwareDatetime = Field(alias="msft:expiry")
    token: SecretStr


@dataclass
class TransferBudget:
    deadline: float
    maximum: int
    transferred: int = 0
    hits: int = 0
    objects: dict[str, int] = field(default_factory=dict)
    failure: UpstreamFailure | None = None


class AssetClient:
    def __init__(self, client: httpx.AsyncClient, upstream: UpstreamJSON, settings: Settings):
        self._client = client
        self._upstream = upstream
        self._settings = settings
        # Shared cache uses immutable unsigned scene paths, never tokens or farm geometry.
        cache_settings = settings.model_copy(update={"cache_max_entries": min(settings.cache_max_entries, 128)})
        self._ranges = LocalTTLCache[tuple[bytes, int]](cache_settings)
        self._tokens = LocalTTLCache[SASToken](settings)
        self._token_lock = asyncio.Lock()

    async def _token(self, url: str) -> bytes:
        account = urlsplit(url).hostname.split(".")[0]
        async with self._token_lock:
            token = self._tokens.get(account)
            if token is None or (token.expires - datetime.now(UTC)).total_seconds() < 30:
                payload = await self._upstream.get(f"{PC_TOKEN_ROOT}/{account}/sentinel2-l2", {})
                try:
                    token = SASToken.model_validate(payload)
                    raw = token.token.get_secret_value().lstrip("?")
                    if (len(raw) > 4096 or "sig" not in parse_qs(raw)
                            or (token.expires - datetime.now(UTC)).total_seconds() < 30):
                        raise ValueError("Invalid token.")
                    raw.encode("ascii")
                except (TypeError, ValueError):
                    raise UpstreamFailure("access_restricted", "Satellite access token was unavailable.") from None
                self._tokens.put(account, token)
            return token.token.get_secret_value().lstrip("?").encode("ascii")

    async def fetch_range(self, url: str, start: int, budget: TransferBudget) -> tuple[bytes, int]:
        if not approved_asset(url) or start < 0 or start >= 536_870_912 or start % BLOCK_BYTES:
            raise UpstreamFailure("invalid_output", "Invalid satellite asset or byte range.")
        key = f"{url}|{start}"
        cached = self._ranges.get(key)
        if cached is not None:
            budget.hits += 1
            budget.objects[url] = cached[1]
            return cached
        if budget.transferred + BLOCK_BYTES > budget.maximum:
            raise UpstreamFailure("upstream_unavailable", "Satellite transfer exceeds the request budget.")
        try:
            async with asyncio.timeout_at(asyncio.get_running_loop().time() + max(0, budget.deadline - time.monotonic())):
                token = await self._token(url)
                chunk = await self._read_range(url, start, token, budget)
        except (httpx.HTTPError, TimeoutError):
            raise UpstreamFailure("timeout", "Satellite range request failed or timed out.") from None
        self._ranges.put(key, chunk)
        budget.objects[url] = chunk[1]
        return chunk

    async def _read_range(self, url: str, start: int, token: bytes, budget: TransferBudget) -> tuple[bytes, int]:
        end = start + BLOCK_BYTES - 1
        for attempt in range(self._settings.provider_attempts):
            async with self._client.stream(
                "GET", url, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
                extensions={"pc_sas": token}, timeout=self._settings.geo_range_timeout_seconds,
            ) as response:
                status = response.status_code
                if status == 206:
                    matched = CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
                    if not matched:
                        raise UpstreamFailure("invalid_output", "Satellite byte range was invalid.")
                    first, last, total = map(int, matched.groups())
                    if not (first == start <= last == min(end, total - 1) < total <= 536_870_912):
                        raise UpstreamFailure("invalid_output", "Unexpected satellite byte range.")
                    if response.headers.get("Content-Encoding", "identity") != "identity":
                        raise UpstreamFailure("invalid_output", "Encoded satellite byte range was rejected.")
                    data = bytearray()
                    async for part in response.aiter_raw():
                        budget.transferred += len(part)
                        if len(data) + len(part) > last - first + 1 or budget.transferred > budget.maximum:
                            raise UpstreamFailure("invalid_output", "Satellite byte range exceeded its limit.")
                        data.extend(part)
                    if len(data) != last - first + 1:
                        raise UpstreamFailure("invalid_output", "Satellite byte range was incomplete.")
                    return bytes(data), total
                if status in (401, 403):
                    raise UpstreamFailure("access_restricted", "Satellite asset authorization failed.")
                if status not in (429, 500, 502, 503, 504):
                    raise UpstreamFailure("upstream_unavailable", "Satellite asset refused a bounded range request.")
                delay = _retry_delay(response.headers.get("Retry-After"), attempt)
            if attempt + 1 < self._settings.provider_attempts:
                await asyncio.sleep(delay)
        code = "rate_limited" if status == 429 else "upstream_unavailable"
        raise UpstreamFailure(code, "Satellite asset was temporarily unavailable.")


class RangeFile(io.RawIOBase):
    """GDAL reads this seekable file within an AnyIO worker. Networking stays in HTTPX."""

    def __init__(self, url: str, assets: AssetClient, budget: TransferBudget):
        self._url, self._assets, self._budget = url, assets, budget
        self._pos = 0
        self._start = 0
        self._block, self._length = self._fetch(0)

    def _fetch(self, start: int) -> tuple[bytes, int]:
        try:
            return from_thread.run(self._assets.fetch_range, self._url, start, self._budget)
        except UpstreamFailure as exc:
            self._budget.failure = exc
            raise OSError("Satellite range was unavailable.") from None

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_CUR:
            offset += self._pos
        elif whence == io.SEEK_END:
            offset += self._length
        if offset < 0:
            raise OSError("Negative satellite file offset.")
        self._pos = offset
        return offset

    def read(self, size: int = -1) -> bytes:
        remaining = max(0, self._length - self._pos)
        size = remaining if size < 0 else min(size, remaining)
        if size > 16_777_216:
            raise OSError("Satellite file read exceeded its size limit.")
        data = bytearray()
        end = self._pos + size
        while self._pos < end:
            start = self._pos // BLOCK_BYTES * BLOCK_BYTES
            if start != self._start:
                self._block, length = self._fetch(start)
                if length != self._length:
                    raise OSError("Satellite object size changed.")
                self._start = start
            offset = self._pos - start
            part = self._block[offset:offset + end - self._pos]
            data.extend(part)
            self._pos += len(part)
        return bytes(data)

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

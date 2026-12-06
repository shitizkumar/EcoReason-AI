import asyncio
import json
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from pydantic import SecretStr

from ecoreason_api.providers import ProviderUnavailable

MARKET_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_BODY_BYTES = 1_048_576


class UpstreamFailure(ProviderUnavailable):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class MarketKeyTransport(httpx.AsyncBaseTransport):
    """Add the query credential below HTTPX's request URL logging layer."""

    def __init__(self, transport: httpx.AsyncBaseTransport, key: SecretStr | None):
        self._transport = transport
        self._key = key

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if str(request.url.copy_with(query=None)) == MARKET_URL and self._key:
            request = httpx.Request(
                request.method,
                request.url.copy_merge_params({"api-key": self._key.get_secret_value()}),
                headers=request.headers,
                stream=request.stream,
                extensions=request.extensions,
            )
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()


def _retry_delay(header: str | None, attempt: int) -> float:
    if header:
        if header.isascii() and header.isdecimal() and len(header) <= 8:
            return float(header)
        try:
            retry_at = parsedate_to_datetime(header)
            return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    return 0.2 * (2**attempt)


class UpstreamJSON:
    def __init__(self, client: httpx.AsyncClient, attempts: int) -> None:
        self._client = client
        self._attempts = attempts

    async def get(self, url: str, params: dict[str, str | int | float]) -> object:
        return await self._request("GET", url, params=params)

    async def post(self, url: str, payload: dict, headers: dict[str, str]) -> object:
        # Only explicit rate-limit responses are safe to retry for billable operations.
        return await self._request("POST", url, json=payload, headers=headers)

    async def search(self, url: str, payload: dict) -> object:
        """Read-only provider search with a POST body to keep parameters out of URLs."""
        return await self._request("POST", url, read_only=True, json=payload)

    async def _request(self, method: str, url: str, *, read_only: bool = False, **options) -> object:
        last_code = "upstream_unavailable"
        retry_reads = method == "GET" or read_only
        retryable = RETRYABLE_STATUS if retry_reads else {429}
        for attempt in range(self._attempts):
            delay = _retry_delay(None, attempt)
            try:
                async with self._client.stream(method, url, **options) as response:
                    if response.status_code == 200:
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > MAX_BODY_BYTES:
                                raise UpstreamFailure("invalid_output", "Upstream response exceeds the size limit.")
                            body.extend(chunk)
                        try:
                            return json.loads(body)
                        except (ValueError, RecursionError):
                            raise UpstreamFailure("invalid_output", "Upstream returned invalid JSON.") from None
                    if response.status_code not in retryable:
                        code = "auth_rejected" if response.status_code in (401, 403) else "upstream_unavailable"
                        raise UpstreamFailure(code, "Upstream rejected the request.")
                    last_code = "rate_limited" if response.status_code == 429 else "upstream_unavailable"
                    delay = _retry_delay(response.headers.get("Retry-After"), attempt)
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                last_code = "timeout" if isinstance(exc, httpx.TimeoutException) else "upstream_unavailable"
                if not retry_reads:
                    raise UpstreamFailure(last_code, "Upstream request failed.") from None
            except httpx.HTTPError:
                raise UpstreamFailure("upstream_unavailable", "Upstream request failed.") from None
            if attempt + 1 < self._attempts:
                await asyncio.sleep(delay)
        raise UpstreamFailure(last_code, "Upstream service is temporarily unavailable.")

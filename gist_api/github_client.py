import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum, auto
from itertools import count
from time import monotonic
from urllib.parse import quote

import httpx
from cachetools import TTLCache
from pydantic import BaseModel

_CACHE_TTL_SECONDS = 60
_CACHE_MAX_USERS = 256


class Gist(BaseModel):
    id: str
    description: str | None = None
    html_url: str


@dataclass(frozen=True)
class GistLookup:
    gists: list[Gist]
    cached: bool


class Failure(Enum):
    NOT_FOUND = auto()
    ANONYMOUS_QUOTA = auto()
    AUTHENTICATED_QUOTA = auto()
    THROTTLED = auto()
    HTTP_STATUS = auto()
    TIMEOUT = auto()
    UNREACHABLE = auto()
    INVALID_RESPONSE = auto()


class GitHubError(Exception):
    def __init__(
        self,
        reason: Failure,
        *,
        upstream_status: int | None = None,
        retry_after: str | None = None,
    ) -> None:
        super().__init__(reason.name)
        self.reason = reason
        self.upstream_status = upstream_status
        self.retry_after = retry_after


class GitHubClient:
    def __init__(self, http: httpx.AsyncClient, timeout: float) -> None:
        self._http = http
        self.timeout = timeout
        self._cache: TTLCache[str, list[Gist]] = TTLCache(
            maxsize=_CACHE_MAX_USERS, ttl=_CACHE_TTL_SECONDS, timer=monotonic
        )

    async def list_public_gists(self, user: str) -> GistLookup:
        key = user.lower()
        if (cached := self._cache.get(key)) is not None:
            return GistLookup(cached, cached=True)
        try:
            async with asyncio.timeout(self.timeout):
                gists = await self._fetch_pages(user)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise GitHubError(Failure.TIMEOUT) from exc
        except httpx.HTTPStatusError as exc:
            raise _classify_status(exc.response) from exc
        except httpx.RequestError as exc:
            raise GitHubError(Failure.UNREACHABLE) from exc
        self._cache[key] = gists
        return GistLookup(gists, cached=False)

    async def _fetch_pages(self, user: str) -> list[Gist]:
        gists: list[Gist] = []
        endpoint = f"/users/{quote(user, safe='')}/gists"
        for page in count(1):
            response = await self._http.get(
                endpoint, params={"per_page": 100, "page": page}
            )
            response.raise_for_status()
            gists.extend(_public_gists(response))
            # Check for another page without using an upstream-provided URL.
            if "next" not in response.links:
                return gists


@asynccontextmanager
async def open_github_client(
    token: str, timeout: float, transport: httpx.AsyncBaseTransport | None
) -> AsyncGenerator[GitHubClient, None]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ee-devops-gists",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        headers=headers,
        timeout=timeout,
        transport=transport,
        follow_redirects=True,
    ) as http:
        yield GitHubClient(http, timeout)


def _public_gists(response: httpx.Response) -> list[Gist]:
    try:
        entries = response.json()
        if not isinstance(entries, list):
            raise GitHubError(Failure.INVALID_RESPONSE)
        gists = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise GitHubError(Failure.INVALID_RESPONSE)
            if entry.get("public") is True:
                gists.append(Gist.model_validate(entry))
        return gists
    except ValueError as exc:
        raise GitHubError(Failure.INVALID_RESPONSE) from exc


def _classify_status(response: httpx.Response) -> GitHubError:
    status = response.status_code
    if status == 404:
        return GitHubError(Failure.NOT_FOUND)

    retry_after = response.headers.get("Retry-After")
    quota_exhausted = response.headers.get("X-RateLimit-Remaining") == "0"
    if status == 429 or (
        status == 403
        and (retry_after or quota_exhausted or _mentions_rate_limit(response))
    ):
        if not quota_exhausted:
            reason = Failure.THROTTLED
        elif "Authorization" in response.request.headers:
            reason = Failure.AUTHENTICATED_QUOTA
        else:
            reason = Failure.ANONYMOUS_QUOTA
        return GitHubError(reason, retry_after=retry_after)
    return GitHubError(Failure.HTTP_STATUS, upstream_status=status)


def _mentions_rate_limit(response: httpx.Response) -> bool:
    try:
        body = response.json()
    except ValueError:
        return False
    return (
        isinstance(body, dict) and "rate limit" in str(body.get("message", "")).lower()
    )

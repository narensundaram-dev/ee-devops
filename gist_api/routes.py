import logging
import re
from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api_contract import GIST_GET_RESPONSES, GIST_HEAD_RESPONSES, HealthStatus
from .github_client import Failure, Gist, GitHubClient, GitHubError

router = APIRouter()
logger = logging.getLogger("uvicorn.error")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}(?:\[bot\])?")
_DEFAULT_PAGE_SIZE = 5

_RATE_LIMIT_DETAILS = {
    Failure.ANONYMOUS_QUOTA: (
        "GitHub's anonymous request quota is exhausted. Set GITHUB_TOKEN in .env "
        "and restart the service, or retry after the quota resets."
    ),
    Failure.AUTHENTICATED_QUOTA: (
        "GitHub's authenticated request quota is exhausted. Retry after the quota resets."
    ),
    Failure.THROTTLED: "GitHub is temporarily throttling requests. Wait before retrying.",
}


GitHubLogin = Annotated[
    str, Path(description="GitHub account login.", examples=["octocat"])
]
GistPage = Annotated[int, Query(ge=1, description="Page number, starting at 1.")]
GistsPerPage = Annotated[
    int, Query(ge=1, le=100, description="Maximum number of public gists per page.")
]


@router.get(
    "/_service/health",
    tags=["Operations"],
    operation_id="checkHealth",
    summary="Check service liveness",
    description="Confirms the API process is responding without contacting GitHub.",
)
async def health() -> HealthStatus:
    return HealthStatus(status="ok")


@router.get(
    "/{user}",
    response_model=list[Gist],
    responses=GIST_GET_RESPONSES,
    tags=["Gists"],
    operation_id="listPublicGists",
    summary="List a page of a user's public gists",
)
async def public_gists(
    user: GitHubLogin,
    request: Request,
    response: Response,
    *,
    page: GistPage = 1,
    per_page: GistsPerPage = _DEFAULT_PAGE_SIZE,
) -> list[Gist] | JSONResponse:
    if not LOGIN.fullmatch(user):
        return _error_response(
            400, "invalid GitHub username", _invalid_login_detail(user), user=user
        )

    github: GitHubClient = request.app.state.github
    try:
        lookup = await github.list_public_gists(user)
    except GitHubError as error:
        return _github_error_response(error, user, github.timeout)

    total = len(lookup.gists)
    start = (page - 1) * per_page
    gists = lookup.gists[start : start + per_page]
    response.headers["X-Gist-Cache"] = "HIT" if lookup.cached else "MISS"
    response.headers["X-Gist-Count"] = str(len(gists))
    response.headers["X-Gist-Total"] = str(total)
    if total == 0:
        response.headers["X-Gist-Result"] = "no-public-gists"
        logger.info(
            "No public gists for %s (cache %s)", user, response.headers["X-Gist-Cache"]
        )
    else:
        logger.info(
            "Returning %d of %d public gists for %s on page %d (cache %s)",
            len(gists),
            total,
            user,
            page,
            response.headers["X-Gist-Cache"],
        )
    return gists


@router.head(
    "/{user}",
    response_class=Response,
    responses=GIST_HEAD_RESPONSES,
    tags=["Gists"],
    operation_id="getPublicGistHeaders",
    summary="Get public gist response headers",
)
async def public_gist_headers(
    user: GitHubLogin,
    request: Request,
    response: Response,
    *,
    page: GistPage = 1,
    per_page: GistsPerPage = _DEFAULT_PAGE_SIZE,
) -> Response:
    result = await public_gists(user, request, response, page=page, per_page=per_page)
    if isinstance(result, JSONResponse):
        return Response(status_code=result.status_code, headers=result.headers)
    head = Response(headers={**response.headers, "Content-Type": "application/json"})
    # No success body is serialized, so its representation length is unknown.
    del head.headers["content-length"]
    return head


async def route_error(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404:
        return _error_response(
            404, "route not found", "Use GET /<user>, for example GET /octocat."
        )
    if exc.status_code == 405:
        # With separate GET and HEAD routes, Starlette reports only the first match.
        headers = exc.headers
        detail = f"Use GET on {request.url.path}."
        if "/" not in request.url.path[1:]:
            headers = {"Allow": "GET, HEAD"}
            detail = "Use GET or HEAD on /<user>."
        return _error_response(405, "method not allowed", detail, headers)
    return await http_exception_handler(request, exc)


def _invalid_login_detail(user: str) -> str:
    if "." in user:
        return "Dots are not allowed in GitHub usernames. Use the GitHub account login, not a domain name."
    return (
        "Use a GitHub login starting with a letter or digit, up to 100 letters, "
        "digits, hyphens or underscores, with an optional [bot] suffix."
    )


def _github_error_response(
    error: GitHubError, user: str, timeout: float
) -> JSONResponse:
    reason = error.reason
    if reason in _RATE_LIMIT_DETAILS:
        headers = {"Retry-After": error.retry_after} if error.retry_after else None
        return _error_response(
            429,
            "GitHub rate limit exceeded",
            _RATE_LIMIT_DETAILS[reason],
            headers,
            user=user,
        )
    if reason is Failure.NOT_FOUND:
        return _error_response(
            404,
            "GitHub user not found",
            "GitHub did not find that account. Check the spelling and use the exact GitHub login.",
            user=user,
        )
    if reason is Failure.TIMEOUT:
        return _error_response(
            504,
            "GitHub request timed out",
            f"GitHub did not finish responding within {timeout:g} seconds. Try again shortly.",
            user=user,
        )

    if reason is Failure.UNREACHABLE:
        detail = "The service could not reach GitHub. Try again shortly."
    elif reason is Failure.INVALID_RESPONSE:
        detail = "GitHub returned an invalid gist response."
    elif error.upstream_status == 401:
        detail = "GitHub requires valid authentication. Check GITHUB_TOKEN in .env and restart the service."
    elif error.upstream_status == 403:
        detail = "GitHub denied the request. If a token is configured, check that it can read public gists."
    else:
        detail = f"GitHub returned an unexpected HTTP {error.upstream_status} response."
    return _error_response(502, "GitHub request failed", detail, user=user)


def _error_response(
    status: int,
    message: str,
    detail: str,
    headers: Mapping[str, str] | None = None,
    *,
    user: str | None = None,
) -> JSONResponse:
    if user is not None:
        logger.warning(
            "Gist lookup for %.100r returned HTTP %d: %s", user, status, detail
        )
    return JSONResponse(
        {"error": message, "detail": detail}, status_code=status, headers=headers
    )

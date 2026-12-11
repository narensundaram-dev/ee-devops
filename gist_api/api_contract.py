from typing import Literal

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    error: str
    detail: str


class HealthStatus(BaseModel):
    status: Literal["ok"]


_GIST_HEADERS = {
    "X-Gist-Count": {
        "description": "Number of public gists on this page.",
        "schema": {"type": "integer", "minimum": 0},
    },
    "X-Gist-Total": {
        "description": "Number of public gists across all pages.",
        "schema": {"type": "integer", "minimum": 0},
    },
    "X-Gist-Result": {
        "description": "Present only when the user has no public gists.",
        "schema": {"type": "string", "enum": ["no-public-gists"]},
    },
    "X-Gist-Cache": {
        "description": "Whether this lookup was served from the in-process cache.",
        "schema": {"type": "string", "enum": ["HIT", "MISS"]},
    },
}

_ERROR_DESCRIPTIONS = {
    400: "The path segment is not a valid GitHub login.",
    404: "GitHub could not find the account.",
    429: "GitHub throttled the lookup or the request quota was exhausted.",
    502: "GitHub was unreachable or returned an unexpected response.",
    504: "The GitHub lookup exceeded the service timeout.",
}

_RETRY_AFTER = {
    "Retry-After": {
        "description": "When to retry, if provided by GitHub.",
        "schema": {"type": "string"},
    }
}

GIST_GET_RESPONSES = {
    200: {
        "description": "The requested page of public gists, or an empty array.",
        "headers": _GIST_HEADERS,
    },
    **{
        status: {"description": description, "model": ErrorResponse}
        for status, description in _ERROR_DESCRIPTIONS.items()
    },
}
GIST_GET_RESPONSES[429]["headers"] = _RETRY_AFTER

GIST_HEAD_RESPONSES = {
    200: {
        "description": "The same headers as GET, without a body.",
        "headers": _GIST_HEADERS,
    },
    **{
        status: {"description": description}
        for status, description in _ERROR_DESCRIPTIONS.items()
    },
    422: {"description": "Invalid pagination parameters."},
}
GIST_HEAD_RESPONSES[429]["headers"] = _RETRY_AFTER

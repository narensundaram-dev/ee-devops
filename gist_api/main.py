import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import httpx
from dotenv import dotenv_values
from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException

from .github_client import open_github_client
from .routes import route_error, router

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def _github_token() -> str:
    token = os.getenv("GITHUB_TOKEN")
    if token is None:
        token = dotenv_values(ENV_FILE).get("GITHUB_TOKEN")
    return (token or "").strip()


@asynccontextmanager
async def _lifespan(
    app: FastAPI, *, transport: httpx.AsyncBaseTransport | None, timeout: float
) -> AsyncGenerator[None, None]:
    async with open_github_client(_github_token(), timeout, transport) as github:
        app.state.github = github
        yield


def create_app(
    transport: httpx.AsyncBaseTransport | None = None, timeout: float = 5.0
) -> FastAPI:
    application = FastAPI(
        title="GitHub Gists API",
        version="1.0.0",
        description=(
            "Lists public gists for a GitHub account, five per page by default."
        ),
        servers=[
            {"url": "/", "description": "Current HTTPS origin (Swagger UI)"},
            {"url": "https://localhost:8080", "description": "Docker Compose"},
            {"url": "https://localhost:8081", "description": "Local development"},
        ],
        lifespan=partial(_lifespan, transport=transport, timeout=timeout),
        exception_handlers={StarletteHTTPException: route_error},
        openapi_url="/_service/openapi.json",
        docs_url="/_service/docs",
        swagger_ui_oauth2_redirect_url=None,
        redoc_url=None,
        redirect_slashes=False,
    )
    application.include_router(router)
    return application


app = create_app()

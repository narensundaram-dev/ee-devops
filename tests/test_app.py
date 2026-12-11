import asyncio
import json
import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from gist_api import github_client, main

OPENAPI_FILE = Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.json"


@asynccontextmanager
async def api_client(upstream, *, token="", timeout=1.0):
    app = main.create_app(transport=httpx.MockTransport(upstream), timeout=timeout)
    with patch.dict(os.environ):
        if token is None:
            os.environ.pop("GITHUB_TOKEN", None)
        else:
            os.environ["GITHUB_TOKEN"] = token
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            yield client


class GistsAPITest(unittest.IsolatedAsyncioTestCase):
    async def test_cache_normalizes_usernames_and_stores_empty_results(self):
        requests = []

        def upstream(request):
            requests.append(request.url.path)
            return httpx.Response(200, json=[])

        async with api_client(upstream) as client:
            first = await client.get("/Example")
            second = await client.get("/example")
            head = await client.head("/EXAMPLE")
        self.assertEqual(requests, ["/users/Example/gists"])
        self.assertEqual(first.headers["X-Gist-Cache"], "MISS")
        self.assertEqual(second.headers["X-Gist-Cache"], "HIT")
        self.assertEqual(second.json(), [])
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.headers["X-Gist-Cache"], "HIT")
        self.assertEqual(head.headers["X-Gist-Count"], "0")
        self.assertEqual(head.content, b"")

    async def test_cache_expires_and_is_bounded(self):
        now = 0.0

        def clock():
            return now

        def upstream(_):
            return httpx.Response(200, json=[])

        with (
            patch.object(github_client, "monotonic", clock),
            patch.object(github_client, "_CACHE_MAX_USERS", 2),
        ):
            async with api_client(upstream) as client:
                await client.get("/first")
                await client.get("/second")
                self.assertEqual(
                    (await client.get("/first")).headers["X-Gist-Cache"], "HIT"
                )
                await client.get("/third")
                now = 59.0
                self.assertEqual(
                    (await client.get("/first")).headers["X-Gist-Cache"], "HIT"
                )
                self.assertEqual(
                    (await client.get("/second")).headers["X-Gist-Cache"], "MISS"
                )
                now = 60.0
                self.assertEqual(
                    (await client.get("/first")).headers["X-Gist-Cache"], "MISS"
                )

    async def test_failed_page_does_not_cache_partial_results(self):
        pages = []
        gist = {
            "id": "one",
            "html_url": "https://gist.github.com/octocat/one",
            "public": True,
        }

        def upstream(request):
            page = request.url.params["page"]
            pages.append(page)
            if page == "1":
                return httpx.Response(
                    200,
                    json=[gist],
                    headers={
                        "Link": '<https://api.github.com/user/123/gists?page=2>; rel="next"'
                    },
                )
            return (
                httpx.Response(503) if len(pages) == 2 else httpx.Response(200, json=[])
            )

        async with api_client(upstream) as client:
            failed = await client.get("/octocat")
            recovered = await client.get("/octocat")
            cached = await client.get("/octocat")
        self.assertEqual(failed.status_code, 502)
        self.assertNotIn("X-Gist-Cache", failed.headers)
        self.assertEqual(recovered.headers["X-Gist-Cache"], "MISS")
        self.assertEqual(cached.headers["X-Gist-Cache"], "HIT")
        self.assertEqual([entry["id"] for entry in cached.json()], ["one"])
        self.assertEqual(pages, ["1", "2", "1", "2"])

    async def test_operational_endpoints_preserve_username_routes(self):
        def upstream(request):
            self.assertEqual(request.url.path, "/users/docs/gists")
            return httpx.Response(200, json=[])

        async with api_client(upstream) as client:
            health = await client.get("/_service/health")
            docs = await client.get("/_service/docs")
            openapi = await client.get("/_service/openapi.json")
            old_path = await client.get("/docs")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(docs.status_code, 200)
        self.assertIn("/_service/openapi.json", docs.text)
        self.assertEqual(old_path.json(), [])
        self.assertEqual(openapi.status_code, 200)
        spec = openapi.json()
        self.assertEqual(spec, json.loads(OPENAPI_FILE.read_text(encoding="utf-8")))
        gist_operations = spec["paths"]["/{user}"]
        self.assertEqual(set(gist_operations), {"get", "head"})
        self.assertIn(
            "X-Gist-Cache", gist_operations["get"]["responses"]["200"]["headers"]
        )
        self.assertIn(
            "X-Gist-Total", gist_operations["get"]["responses"]["200"]["headers"]
        )
        self.assertIn(
            "Retry-After", gist_operations["get"]["responses"]["429"]["headers"]
        )
        for operation in gist_operations.values():
            params = {param["name"]: param["schema"] for param in operation["parameters"]}
            self.assertEqual(params["page"]["default"], 1)
            self.assertEqual(params["per_page"]["default"], 5)
            self.assertIn("422", operation["responses"])
        self.assertNotIn("content", gist_operations["head"]["responses"]["200"])
        self.assertNotIn("content", gist_operations["head"]["responses"]["422"])

    async def test_octocat_only_returns_public_gists_from_all_pages(self):
        first = {
            "id": "one",
            "description": "Example",
            "html_url": "https://gist.github.com/octocat/one",
        }
        second = {
            "id": "two",
            "description": None,
            "html_url": "https://gist.github.com/octocat/two",
        }
        pages = []

        def upstream(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "api.github.com")
            self.assertEqual(request.url.path, "/users/octocat/gists")
            self.assertEqual(request.url.params["per_page"], "100")
            self.assertEqual(request.headers["Authorization"], "Bearer test-token")
            page = request.url.params["page"]
            pages.append(page)
            if page == "1":
                return httpx.Response(
                    200,
                    json=[
                        {**first, "public": True},
                        {"id": "private", "public": False},
                    ],
                    headers={
                        "Link": '<https://api.github.com/user/123/gists?page=2>; rel="next"'
                    },
                )
            self.assertEqual(page, "2")
            return httpx.Response(200, json=[{**second, "public": True}])

        async with api_client(upstream, token="test-token") as client:
            response = await client.get("/octocat")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [first, second])
        self.assertEqual(response.headers["X-Gist-Count"], "2")
        self.assertNotIn("X-Gist-Result", response.headers)
        self.assertEqual(pages, ["1", "2"])

    async def test_pagination_uses_cached_public_gists_across_upstream_pages(self):
        upstream_pages = []

        def upstream(request):
            page = int(request.url.params["page"])
            upstream_pages.append(page)
            ids = range(1, 8) if page == 1 else range(8, 13)
            gists = [
                {"id": str(i), "html_url": f"https://gist.github.com/{i}", "public": True}
                for i in ids
            ]
            if page == 1:
                gists.insert(2, {"id": "private", "public": False})
                return httpx.Response(
                    200,
                    json=gists,
                    headers={
                        "Link": '<https://api.github.com/users/octocat/gists?page=2>; rel="next"'
                    },
                )
            return httpx.Response(200, json=gists)

        async with api_client(upstream) as client:
            for path, ids, cache in (
                ("/octocat", range(1, 6), "MISS"),
                ("/octocat?page=2", range(6, 11), "HIT"),
                ("/octocat?page=3", range(11, 13), "HIT"),
                ("/octocat?page=4", range(0), "HIT"),
                ("/octocat?page=2&per_page=3", range(4, 7), "HIT"),
            ):
                with self.subTest(path=path):
                    page = await client.get(path)
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual(
                        [gist["id"] for gist in page.json()], [str(i) for i in ids]
                    )
                    self.assertEqual(page.headers["X-Gist-Count"], str(len(ids)))
                    self.assertEqual(page.headers["X-Gist-Total"], "12")
                    self.assertEqual(page.headers["X-Gist-Cache"], cache)
                    self.assertNotIn("X-Gist-Result", page.headers)

            head = await client.head("/octocat?page=3")
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.content, b"")
        self.assertEqual(head.headers["X-Gist-Count"], "2")
        self.assertEqual(head.headers["X-Gist-Total"], "12")
        self.assertEqual(head.headers["X-Gist-Cache"], "HIT")
        self.assertEqual(upstream_pages, [1, 2])

    async def test_invalid_page_parameters_do_not_call_github(self):
        def upstream(_):
            self.fail("GitHub should not be called for invalid pagination")

        async with api_client(upstream) as client:
            for query in ("page=0", "page=abc", "per_page=0", "per_page=101"):
                with self.subTest(query=query):
                    path = f"/octocat?{query}"
                    response = await client.get(path)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(
                        response.json()["detail"][0]["loc"],
                        ["query", query.split("=")[0]],
                    )
                    head = await client.head(path)
                    self.assertEqual(head.status_code, 422)
                    self.assertEqual(head.content, b"")

    async def test_no_public_gists_is_a_successful_empty_array(self):
        def upstream(request):
            self.assertEqual(request.url.path, "/users/narensundaram-dev/gists")
            return httpx.Response(200, json=[])

        with self.assertLogs("uvicorn.error", level="INFO") as logs:
            async with api_client(upstream) as client:
                response = await client.get("/narensundaram-dev")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        self.assertEqual(response.headers["X-Gist-Count"], "0")
        self.assertEqual(response.headers["X-Gist-Total"], "0")
        self.assertEqual(response.headers["X-Gist-Result"], "no-public-gists")
        self.assertIn(
            "No public gists for narensundaram-dev (cache MISS)", logs.output[0]
        )

    async def test_token_from_dotenv_and_environment_precedence(self):
        with TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("GITHUB_TOKEN=file-token\n")
            for token, expected in (
                (None, "Bearer file-token"),
                ("env-token", "Bearer env-token"),
                ("", None),
            ):
                with (
                    self.subTest(token=token),
                    patch.object(main, "ENV_FILE", env_file),
                ):

                    def upstream(request, *, expected=expected):
                        self.assertEqual(request.headers.get("Authorization"), expected)
                        return httpx.Response(200, json=[])

                    async with api_client(upstream, token=token) as client:
                        response = await client.get("/octocat")
                    self.assertEqual(response.status_code, 200)

    async def test_upstream_responses(self):
        cases = [
            (404, {}, {}, 404, "GitHub user not found", "did not find that account"),
            (
                403,
                {},
                {"X-RateLimit-Remaining": "0"},
                429,
                "GitHub rate limit exceeded",
                "anonymous request quota is exhausted",
            ),
            (
                403,
                {"message": "Secondary rate limit."},
                {},
                429,
                "GitHub rate limit exceeded",
                "temporarily throttling requests",
            ),
            (
                429,
                {},
                {"Retry-After": "60"},
                429,
                "GitHub rate limit exceeded",
                "Wait before retrying",
            ),
            (401, {}, {}, 502, "GitHub request failed", "Check GITHUB_TOKEN in .env"),
            (403, {}, {}, 502, "GitHub request failed", "GitHub denied the request"),
            (503, {}, {}, 502, "GitHub request failed", "unexpected HTTP 503"),
            (
                200,
                {"unexpected": True},
                {},
                502,
                "GitHub request failed",
                "invalid gist response",
            ),
        ]
        for status, body, headers, expected_status, expected_error, detail in cases:
            with self.subTest(status=status, body=body, headers=headers):

                def upstream(request, *, status=status, body=body, headers=headers):
                    self.assertNotIn("Authorization", request.headers)
                    return httpx.Response(status, json=body, headers=headers)

                async with api_client(upstream) as client:
                    response = await client.get("/octocat")
                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(response.json()["error"], expected_error)
                self.assertIn(detail, response.json()["detail"])
                self.assertEqual(
                    response.headers.get("Retry-After"), headers.get("Retry-After")
                )

    async def test_authenticated_quota_exhausted(self):
        def upstream(_):
            return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"})

        async with api_client(upstream, token="test-token") as client:
            response = await client.get("/octocat")
        self.assertEqual(response.status_code, 429)
        self.assertIn(
            "authenticated request quota is exhausted", response.json()["detail"]
        )

    async def test_network_failure(self):
        def upstream(request):
            raise httpx.ConnectError("network unavailable", request=request)

        async with api_client(upstream) as client:
            response = await client.get("/octocat")
        self.assertEqual(response.status_code, 502)
        self.assertIn("could not reach GitHub", response.json()["detail"])

    async def test_upstream_timeout(self):
        async def upstream(_):
            await asyncio.Event().wait()

        async with api_client(upstream, timeout=0.05) as client:
            response = await client.get("/octocat")
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["error"], "GitHub request timed out")
        self.assertIn("within 0.05 seconds", response.json()["detail"])

    async def test_invalid_username_does_not_call_github(self):
        def upstream(_):
            self.fail("GitHub should not be called for an invalid username")

        async with api_client(upstream) as client:
            dotted = await client.get("/narensundaram.dev")
            other = await client.get("/bad!")
        for response, detail in (
            (dotted, "Dots are not allowed"),
            (other, "starting with a letter or digit"),
        ):
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"], "invalid GitHub username")
            self.assertIn(detail, response.json()["detail"])

    async def test_unknown_route_and_unsupported_method(self):
        def upstream(_):
            self.fail("GitHub should not be called for an invalid route or method")

        async with api_client(upstream) as client:
            missing = await client.get("/")
            method = await client.post("/octocat")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("GET /<user>", missing.json()["detail"])
        self.assertEqual(method.status_code, 405)
        self.assertIn("Use GET or HEAD", method.json()["detail"])
        self.assertEqual(set(method.headers["Allow"].split(", ")), {"GET", "HEAD"})

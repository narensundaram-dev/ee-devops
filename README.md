# GitHub Gists API (FastAPI)

`GET /<user>` returns the user's public GitHub gists as a JSON array, following all pages. Each gist has `id`, `description` (which can be `null`), and `html_url`.

## Architecture

```mermaid
flowchart LR
    Client["Client (curl, browser, Postman)"]
    GitHub["GitHub REST API"]

    subgraph Docker["Docker Compose · shared network namespace"]
        Nginx["NGINX · TLS on :8443"]
        DockerAPI["Uvicorn / FastAPI · 127.0.0.1:8080"]
        DockerCache[("In-memory cache")]
        Nginx -->|"HTTP on container loopback only"| DockerAPI
        DockerAPI --- DockerCache
    end

    subgraph Local["Local development"]
        LocalAPI["Uvicorn / FastAPI · handles TLS directly"]
        LocalCache[("In-memory cache")]
        LocalAPI --- LocalCache
    end

    Client -->|"HTTPS · localhost:8080"| Nginx
    Client -->|"HTTPS · localhost:8081"| LocalAPI
    DockerAPI -->|"HTTPS · fetch all pages on cache miss"| GitHub
    LocalAPI -->|"HTTPS · fetch all pages on cache miss"| GitHub
```

Only HTTPS is exposed on the host. The GitHub token is optional and stays in the API process. Both launch modes use the same local development CA but maintain separate caches.

## Project layout

- [`gist_api/`](gist_api/) — FastAPI entry point, routes, response models, and GitHub client.
- [`tests/`](tests/) — API tests with mocked GitHub responses.
- [`docs/api/`](docs/api/) — OpenAPI spec and Postman collection.
- [`docker/`](docker/) — API image definition; `compose.yaml` at the root wires it to NGINX.
- [`tls/`](tls/) — NGINX and certificate-generation configuration; generated files stay in `.tls/`.

## Build, test, and run

Use Docker Compose for the container, Python 3.14 for local development and tests, and an `openssl` CLI for certificates. Optionally copy `.env.example` to `.env` and set `GITHUB_TOKEN` to avoid GitHub's shared anonymous quota. Restart the service after editing `.env`.

```sh
make build      # Build the Docker API image
make test       # Run local tests with mocked GitHub responses
make run        # Start Docker on https://localhost:8080 (stop with make stop)
make run-local  # Or run locally on https://localhost:8081 (stop with Ctrl-C)
```

Both launch targets generate development certificates and listen only on loopback. `make certs` generates the certificates without starting a service. Nothing installs trust automatically. Trust only the public `.tls/ca.crt`, not the server certificate or private key. If the CA is regenerated, restart the service and replace the old CA in any client where you imported it.

## Verify and use HTTPS

- curl: pass the CA explicitly:

  ```sh
  curl -fsS --cacert .tls/ca.crt https://localhost:8080/octocat
  curl -fsS --cacert .tls/ca.crt https://localhost:8081/_service/health
  ```

- Browser: for example, use a dedicated Firefox development profile. In Settings → Privacy & Security → Certificates → View Certificates → Authorities, import `.tls/ca.crt` and select “Trust this CA to identify websites.” Then open Swagger UI on [Docker](https://localhost:8080/_service/docs) or [local Uvicorn](https://localhost:8081/_service/docs).
- Postman: in Settings → App settings → Certificates, enable **CA certificates** and select `.tls/ca.crt` (PEM). Leave SSL certificate verification on. Import [the collection](docs/api/postman_collection.json); use `https://localhost:8081` as `baseUrl` for local Uvicorn. For Newman: `env -u NODE_TLS_REJECT_UNAUTHORIZED newman run docs/api/postman_collection.json --ssl-extra-ca-certs .tls/ca.crt`.

The [OpenAPI spec](docs/api/openapi.json) is also served at `/_service/openapi.json` on either HTTPS port.

## API behavior

- Pagination: the service follows GitHub's pages and returns one array. Clients don't need page parameters.
- Caching: successful lookups, including empty results, are cached per process for 60 seconds (up to 256 users). `X-Gist-Cache` reports `HIT` or `MISS`. Errors aren't cached.
- Health: `GET /_service/health` returns `200 {"status":"ok"}` without calling GitHub.
- Results include `X-Gist-Count`; an empty list adds `X-Gist-Result: no-public-gists`. `HEAD /<user>` returns the same headers without a body.
- Errors include `error` and `detail`; on `429`, honor `Retry-After` when present. See Swagger or the OpenAPI spec for the full response contract.

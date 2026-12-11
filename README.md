# GitHub Gists API (FastAPI)

`GET /<user>` returns the user's public GitHub gists as a JSON array, following all pages. Each gist has `id`, `description` (which can be `null`), and `html_url`.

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
- Postman: in Settings → App settings → Certificates, enable **CA certificates** and select `.tls/ca.crt` (PEM). Leave SSL certificate verification on. Import [the collection](postman_collection.json); use `https://localhost:8081` as `baseUrl` for local Uvicorn. For Newman: `env -u NODE_TLS_REJECT_UNAUTHORIZED newman run postman_collection.json --ssl-extra-ca-certs .tls/ca.crt`.

The [OpenAPI spec](openapi.json) is also served at `/_service/openapi.json` on either HTTPS port.

## API behavior

- Pagination: the service follows GitHub's pages and returns one array. Clients don't need page parameters.
- Caching: successful lookups, including empty results, are cached per process for 60 seconds (up to 256 users). `X-Gist-Cache` reports `HIT` or `MISS`. Errors aren't cached.
- Health: `GET /_service/health` returns `200 {"status":"ok"}` without calling GitHub.
- Results include `X-Gist-Count`; an empty list adds `X-Gist-Result: no-public-gists`. `HEAD /<user>` returns the same headers without a body.
- Errors include `error` and `detail`; on `429`, honor `Retry-After` when present. See Swagger or the OpenAPI spec for the full response contract.

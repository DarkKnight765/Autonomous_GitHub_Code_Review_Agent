# AGCRA setup

## Frontend development

Use Node.js 22.12+ and npm. Run these commands from the repository root.

```sh
cd frontend
npm ci
npm run dev
```

Open the printed Vite URL with `/#demo` appended. The sample workspace needs no credentials. The development server forwards API and authentication requests to FastAPI on port 8000. For owner sign-in, use the configured HTTPS origin.

Run `npm run build` inside `frontend` before starting FastAPI directly. The server reads `frontend/dist` on startup. Docker builds the frontend automatically and copies the compiled assets into the Python image. Keep GitHub, model, and database credentials on the server.

For the browser suite, run `npx playwright install chromium` and `npm test` after building. The tests use local fixtures for the private workspace.

## Private GitHub App on Render

1. Use the repository Dockerfile for a single free web service with port 8000 and health check `/health`. Set `GROQ_API_KEY`, `REVIEW_MODEL` and `TARGET_REPO=owner/repository`. You can set `GROQ_FALLBACK_MODEL` to a second model on Groq. The allowlist accepts comma-separated full names. No wildcard is implied.
2. Create a dedicated Postgres database with the vector extension available. Set the service's `DATABASE_URL` to the direct TLS connection string. The first startup creates the extension and tables. Leave `REDIS_URL` unset for an embedded worker. Run a single web process in this mode.
3. Install the production dependencies locally. Run `python -m scripts.register_app --origin https://YOUR-SERVICE.onrender.com --name YOUR-UNIQUE-APP --owner-id YOUR-NUMERIC-GITHUB-ID` and open the loopback URL printed by the command. Review the private GitHub App manifest and select only repositories that should be reviewed.
4. Transfer the individual keys in the generated `.env.app` to the service environment. Preserve literal backslash-n sequences in the PEM. Keep these files private. The script refuses to overwrite an existing credentials file. The webhook uses `/webhook` and the sign-in callback uses `/auth/callback` on the specified HTTPS origin.
5. Deploy and check `/health` for the running revision. Open a small test PR. Check for a successful App delivery, one review on that commit, and a completed job in the console. Retire the old repository webhook after the switch. App mode uses short-lived, repository-scoped installation tokens. No personal token is needed for webhook jobs.
6. Sign in as the configured numeric owner to view the latest 100 jobs across allowlisted repositories. Unauthenticated visitors see only the landing page. Session cookies expire after eight hours. Feedback and rule writes require the configured origin.

On rollback to a PAT-only build, restore the matching repository webhook secret, token and webhook before sending more events. Preserve the database. Changing an app secret without updating its sender prevents signed deliveries.

## Local operation

Copy `.env.example` to `.env`. For a PAT webhook use a repository-scoped token with read access to contents and read/write access to pull requests, a random webhook secret and the same allowlist. Configure GitHub for JSON pull request events only. Keep the service on loopback unless you have a trusted HTTPS endpoint. The default Compose stack mounts only `.env`. The native Python process also reads `.env.app` when present, with process variables taking precedence.

```sh
docker compose up --build -d
curl http://127.0.0.1:8000/health
```

For an isolated worker test, stop the local service or choose a different host port with `PORT`. This stack uses a local-only development database and Redis on the Compose network. The check submits a job outside the allowlist, so the worker skips it before calling GitHub or Groq.

```sh
docker compose -p agcra-check -f compose.yaml -f compose.worker.yaml up -d --build --wait
docker compose -p agcra-check -f compose.yaml -f compose.worker.yaml exec -T webhook python -m scripts.check_stack
docker compose -p agcra-check -f compose.yaml -f compose.worker.yaml down
```

## Development and optional settings

Install the service with `python -m pip install -r requirements-prod.txt`. For development, use `python -m pip install -r requirements.txt` in a virtual environment. This installs the same service dependencies plus the test and lint tools. Run `python -m pytest -q` and `python -m benchmarks` from the repository root.

| Setting | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | Port for the local launcher on loopback |
| `AGCRA_DB`, `FEEDBACK_DB_PATH` | `data/agcra.db`, `data/feedback.db` | Local job and feedback files |
| `RAG_ENABLED`, `INDEX_MAX_FILES` | `true`, `350` | Retrieve related code and cap the number of files indexed |
| `EMBEDDING_MODE` | `hash` | Use local hash vectors or opt into `minilm` |
| `MIN_CONFIDENCE` | `0.8` | Minimum confidence for verified findings |
| `GROQ_CONCURRENCY` | `1` | Maximum concurrent model calls per process |

## Operations

- **Workspace** checks the most recent 100 jobs every five seconds while work is queued or running and every 30 seconds when idle in an active tab. Select a review to see findings, file changes, or run details. The time range applies to metrics for the selected repository within that history.
- **File previews** use GitHub's comparison API on demand. New jobs record the pull request title and base commit alongside the head commit. For older reviews the preview uses the current base only if the head still matches. Large or binary patches may be omitted. Source diffs are never stored by the preview endpoint.

- **Delivery** handles opened, synchronized, reopened and ready-for-review events for open, non-draft pull requests. Invalid signatures and unlisted repositories are rejected. Jobs have a 180-second lease renewed every 50 seconds, a 15-minute processing timeout, and at most three attempts with 30- and 60-second retry delays. After a final failure, inspect the error and submit a corrected commit. Replaying a completed delivery does not trigger a second review.
- **Finding ratings** distinguish confirmed and false-positive votes from dismissals. The console uses only explicit decisions on completed reviews for the selected repository in its loaded history. Click the active vote to unset it. Historical Helpful votes remain stored but do not imply a correctness decision. The rating share does not measure missed defects.
- **Storage** keeps job metadata, finding titles, feedback and rules in SQL. The cache can contain source and generated text. Entries expire logically after seven days and are purged on new work. Database vectors live for eight days. Repository contexts and changed code may be sent to the configured model provider. Only enable this integration for approved repositories.
- **Scaling** uses the same SQL job table in both modes. With `REDIS_URL`, start `arq src.worker.WorkerSettings` separately. Redis signals pending work and a periodic scan recovers missed signals. Without Redis the embedded worker drains on startup and sleeps until the next job or retry. Health counters reflect the current web process. Use the dashboard for durable history.
- **Models** use Groq. Existing deployments can keep `LLM_PROVIDER=groq`. The fallback applies only to unavailable or retired models. Rate limits may defer a review. For optional MiniLM embeddings, install `python -m pip install ".[embeddings]"` on a larger worker, cache `all-MiniLM-L6-v2` and set `EMBEDDING_MODE=minilm`. The default hash vectors use no model downloads at runtime.
- **Observability** supports `OTEL_EXPORTER_OTLP_ENDPOINT` for job spans. Set both `USD_PER_M_INPUT` and `USD_PER_M_OUTPUT` for optional single-model cost estimates. The console reports the latest attempt and excludes earlier attempts from token totals. Leave rates empty to omit estimates.

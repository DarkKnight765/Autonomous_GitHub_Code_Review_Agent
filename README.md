# 🤖 AGCRA — Autonomous GitHub Code Review Agent

AGCRA reviews pull requests with a language model. Run it in read-only mode or connect a signed webhook to post inline findings and a summary on GitHub.

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Health check](https://img.shields.io/badge/check-Render%20health-brightgreen.svg)](https://autonomous-github-code-review-agent.onrender.com/health)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Powered by Groq](https://img.shields.io/badge/LLM-Groq%20GPT%20OSS-orange.svg)](https://console.groq.com)

**Render health endpoint** `https://autonomous-github-code-review-agent.onrender.com`

---

## What It Does

Every time a pull request is opened on a connected repository, AGCRA:

1. **Fetches** the PR diff and full file context via GitHub API
2. **Analyzes** the code using GPT-OSS 120B (via Groq) for bugs, security issues, and anti-patterns
3. **Posts** inline review comments at the exact lines with issues
4. **Summarizes** with an overall quality score (1–10) and top concerns
5. **Learns** from dismissed feedback to avoid repeat false positives

## Live Demo

**PR #4** on this repo was reviewed automatically by AGCRA within 60 seconds of opening. It found **20+ security issues** in a realistic e-commerce order management module:

| Severity | Issue | File:Line |
|----------|-------|-----------|
| 🔴 HIGH | Hardcoded production DB credentials + API keys | `order_manager.py:13` |
| 🔴 HIGH | SQL Injection in `get_order()` via string concatenation | `order_manager.py:22` |
| 🔴 HIGH | Shell injection via `subprocess.run(shell=True)` | `order_manager.py:40` |
| 🔴 HIGH | `pickle.loads()` on untrusted input (Remote Code Execution) | `order_manager.py:62` |
| 🔴 HIGH | Directory traversal in `export_orders()` | `order_manager.py:73` |
| 🔴 HIGH | MD5 for credit card hashing (cryptographically broken) | `order_manager.py:45` |
| 🟡 MED | N+1 query pattern in `get_all_orders()` | `order_manager.py:50` |
| 🟡 MED | Resource leak — DB connections never closed | `order_manager.py:22` |
| 🟡 MED | ZeroDivisionError in `apply_discount()` | `order_manager.py:67` |
| + more | ... | ... |

**Quality Score: 2/10** → [See the full review on PR #4 →](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/4)

---

## Architecture

```
PR opened on GitHub
    │  webhook POST (HMAC-verified)
    ▼
FastAPI webhook server (local or Render)
    │  background task dispatched
    ▼
LangGraph Pipeline
    ├── Node 1: Fetch PR diff + metadata (PyGithub)
    ├── Node 2: Fetch full file content for context
    ├── Node 3: Retrieve similar code when a local index is available
    ├── Node 4: Load feedback history (SQLite)
    ├── Node 5: Analyze each file with the selected model
    ├── Node 6: Filter, deduplicate and rank findings
    ├── Node 7: Generate quality score + summary
    └── Node 8: Post only on successful write-enabled runs
```

## Tech Stack

| Component | Technology |
|-----------|-----------|
| **AI / LLM** | [Groq](https://console.groq.com) (openai/gpt-oss-120b) · Anthropic Claude · Google Gemini (optional SDK) |
| **Workflow Engine** | LangGraph (StateGraph) |
| **GitHub Integration** | PyGithub |
| **API Server** | FastAPI + Uvicorn |
| **Feedback Storage** | SQLite |
| **Deployment** | Render (Docker, free tier) |
| **Keep-Alive** | Optional GitHub Actions schedule when enabled |
| **Language** | Python 3.12+ |

---

## Quick start

Use Python 3.12 or newer in a virtual environment. From the repository root, install the lightweight dependencies. Create `.env` from `.env.example` only if you do not already have one.

```bash
python -m pip install -r requirements-prod.txt
```

### Read-only public demo

Set `GROQ_API_KEY`, `LLM_PROVIDER=groq` and `REVIEW_MODEL=openai/gpt-oss-120b`. Run this on a public pull request to try the full analysis without a GitHub token.

```bash
python scripts/run_review.py --repo DarkKnight765/Autonomous_GitHub_Code_Review_Agent --pr 5 --public --dry-run
```

The agent sends the public diff and file context to the selected model. For a demo with no local retrieval, set `RAG_ENABLED=false`. A dry run skips all GitHub writes and saves an ignored `review_pr5_results.json` file locally. Omit `--public` to use a configured GitHub token. Omitting `--dry-run` enables posting and requires a token.

### Automatic reviews

Follow the [setup guide](docs/setup_guide.md) to set `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET` and `TARGET_REPO`. Check provider access and start the listener.

```bash
python start_agent.py --check
python start_agent.py
```

Alternatively, run `docker compose up -d --build --wait` from the project root with a configured `.env`. Docker mounts that file read-only, binds the service to loopback, disables local code retrieval and keeps feedback in a separate named volume. Run `docker compose down` to stop the service.

The server listens on [localhost port 8000](http://127.0.0.1:8000/health). The check uses read-only GitHub and Groq metadata requests. It cannot confirm write permissions. The health endpoint checks local configuration and reports completed and failed reviews since startup. A successful health response alone does not verify GitHub or model access.

For a temporary public webhook, install `pyngrok`, set `NGROK_AUTH_TOKEN` and explicitly run `python start_agent.py --tunnel`. Use a new, private token for each setup.

## Render deployment

Deploy the Dockerfile with the same variables as local webhook mode. Register `https://<your-service>/webhook` in the target repository. Configure the health check at `/health`. The optional GitHub Actions schedule can be disabled by inactivity. Check the workflow and delivery history before claiming uptime.

### Why the Slim Docker Image?

The production `Dockerfile` uses `requirements-prod.txt` which **excludes** `chromadb` and `sentence-transformers` to stay within Render's 512MB free tier RAM limit.  
For local development with full RAG support, use `pip install -r requirements.txt`.

---

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Configuration check and review outcomes |
| `/webhook` | POST | GitHub webhook receiver (HMAC-verified) |

```bash
# Check live server
curl https://autonomous-github-code-review-agent.onrender.com/health
# → {"status":"healthy","service":"AGCRA","version":"0.1.0","reviews_processed":N,"reviews_failed":M}
```

---

## Switching LLM Providers

Select a provider and a currently supported model in `.env`. For Gemini, first install `google-genai`.

```bash
# Groq (default)
LLM_PROVIDER=groq
REVIEW_MODEL=openai/gpt-oss-120b
GROQ_FALLBACK_MODEL=qwen/qwen3.8-27b
GROQ_API_KEY=gsk_...

# Anthropic Claude
LLM_PROVIDER=anthropic
REVIEW_MODEL=<your-current-anthropic-model>
ANTHROPIC_API_KEY=sk-ant-...

# Google Gemini
LLM_PROVIDER=gemini
REVIEW_MODEL=<your-current-gemini-model>
GEMINI_API_KEY=AIza...
```

---

## (Optional) RAG-Powered Context-Aware Reviews

Index your codebase so the agent can cross-reference similar patterns:

```bash
# Requires full requirements: pip install -r requirements.txt
python scripts/index_repo.py --path .
# → Indexes 37+ files, 99+ chunks into ChromaDB
```

RAG is automatically disabled in cloud deployments (no chroma_db directory) to save memory.

---

## Project Structure

```
src/
├── config.py              # Typed configuration and provider validation
├── webhook/               # FastAPI webhook listener
│   ├── app.py             # Routes + HMAC-verified background dispatch
│   ├── security.py        # Webhook signature verification
│   └── models.py          # Pydantic GitHub event models
├── github_client/         # GitHub API wrapper
│   ├── client.py          # PyGithub operations
│   └── diff_parser.py     # Unified diff parser
├── mcp_server/            # MCP server (Claude Desktop compatible)
│   └── server.py          # FastMCP + GitHub tools
├── review/                # LangGraph review pipeline
│   ├── state.py           # ReviewState TypedDict
│   ├── prompts.py         # LLM prompt templates
│   ├── nodes.py           # Node functions (provider-agnostic)
│   └── graph.py           # StateGraph wiring
├── rag/                   # ChromaDB RAG (local dev only)
│   ├── indexer.py         # Codebase indexer
│   └── retriever.py       # Similarity search
└── feedback/              # Feedback learning loop
    ├── store.py            # SQLite dismissed suggestions store
    └── learning.py         # Suppression logic

scripts/
├── run_review.py           # Manual PR review CLI
├── index_repo.py           # RAG codebase indexer
└── test_mcp_server.py      # MCP tool tester

.github/workflows/
└── keep_alive.yml          # Cron: ping Render every 10 min

Dockerfile                  # Slim production image (no chromadb)
requirements.txt            # Full deps (local dev + RAG)
requirements-prod.txt       # Slim deps (cloud deployment)
start_agent.py              # Local server, integration check and optional tunnel
```

---

## Running Tests

```bash
python -m pip install -r requirements-prod.txt pytest pytest-asyncio
python -m pytest tests/ -v
```

---

## License

MIT

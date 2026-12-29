# AGCRA · Autonomous GitHub Code Review Agent

AGCRA is a GitHub App that reviews pull requests when you open them or push new commits. It checks changed lines against related code in the repository and posts a single review with inline comments and suggested fixes.

[**Explore the demo**](https://autonomous-github-code-review-agent.onrender.com/#demo) · [See a GitHub review](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#pullrequestreview-6526450794) · [Live site](https://autonomous-github-code-review-agent.onrender.com/) · [Run locally](#run-locally) · [Setup guide](docs/setup_guide.md)

![AGCRA dashboard showing sample pull requests, review scores and findings by severity](docs/workspace.png)

In the demo, open **Fix checkout pricing → Files changed** to see comments next to the code. You can explore the dashboard without signing in. The sample data resets on reload.

## A review in action

In [demo pull request #7](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7), a checkout function called a pricing helper in another file. The example introduced two bugs. AGCRA flagged both and suggested fixes.

| Where | What went wrong | Suggested fix |
| --- | --- | --- |
| [`pricing.py:9`](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#discussion_r5070759672) | The helper added price and quantity, returning 503 cents for three items priced at 500 cents each. | Multiply the price by the quantity to get 1,500 cents. |
| [`checkout.py:8`](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#discussion_r5070759669) | The checkout function passed only the price, but the helper also required a quantity. | Default the quantity to `1` for single-item purchases. |

After the [helper was fixed](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7/files), the [follow-up review](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#pullrequestreview-6526460584) reported no findings.

## Features

- **Four specialist reviewers.** LangGraph coordinates separate Groq reviews for logic, security, performance and test coverage. A second pass checks proposed comments against the changed lines and nearby code.
- **Cross-file context.** AGCRA finds related functions and callers in Python, JavaScript and TypeScript. For Python, it can flag a changed function signature that breaks a caller outside the pull request diff.
- **Repository rules.** Choose a minimum severity, turn optional suggestions on or off and add guidance such as “Keep public APIs backwards compatible.”
- **Review dashboard.** Search by pull request, commit or finding. Inspect inline comments, track high-severity issues and open **Analytics** for review trends and model token usage.
- **Developer feedback.** Confirm an issue, mark it as a false positive or dismiss it. The review worker loads prior feedback for the repository.
- **Isolated Python checks.** For eligible changes in this repository, [GitHub Actions](.github/workflows/execution.yml) runs regression checks in disposable containers. The Render service verifies the signed results without running pull request code.

## How it works

```mermaid
flowchart LR
    A["GitHub pull request"] --> B["FastAPI webhook"]
    B --> C["Review queue"]
    C --> D["LangGraph worker"]
    D <--> E[("Code index and review history")]
    D --> F["Inline GitHub review"]
    E --> G["React dashboard"]
```

1. **Queue the change.** The [webhook](src/webhook/app.py) verifies GitHub’s signature and checks that the repository is allowed. The [worker](src/worker.py) tracks each job by repository, pull request and commit to avoid duplicate reviews.
2. **Find related code.** The [code search service](src/rag/repository.py) combines name matches with vector search to retrieve relevant code from the exact commit under review.
3. **Check the findings.** The [review workflow](src/review/graph.py) combines verified comments with Python checks, merges duplicates and applies the repository’s severity rules.
4. **Publish the review.** AGCRA checks that the pull request is still open and the commit is current. If a newer commit arrived, it skips the stale review. An incomplete model run cannot produce a clean review.

## Tech stack

| Layer | Technologies |
| --- | --- |
| GitHub integration | GitHub App, signed webhooks, PyGithub, GitHub REST API |
| API and worker | Python 3.12, FastAPI, Pydantic, optional Redis and ARQ |
| AI review | LangGraph, Groq API |
| Code search | Python AST, Tree-sitter for JavaScript and TypeScript, pgvector |
| Storage | PostgreSQL on Neon, SQLite for local development |
| Dashboard | React, TypeScript, Vite, Tailwind CSS, shadcn/ui, TanStack Query, Recharts |
| Deployment and automation | Docker, Render, GitHub Actions |

## Run locally

### Explore the dashboard

With Node.js 22.12+ and npm installed, run these commands from the repository root.

```sh
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite and append `/#demo`. The sample workspace needs no GitHub credentials, model key or backend. See [frontend setup](docs/setup_guide.md#frontend-development) to connect the dashboard to the API.

### Review a public pull request

Use Python 3.12 and a Groq API key. A dry run sends the diff and relevant code to Groq and uses your model quota. It requires no GitHub token and posts no comments.

```sh
git clone https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent.git
cd Autonomous_GitHub_Code_Review_Agent
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-prod.txt
```

In Windows PowerShell, replace the `source` command with `.\.venv\Scripts\Activate.ps1`.

Copy [`.env.example`](.env.example) to `.env`. Set `GROQ_API_KEY` and choose a model available on your account with `REVIEW_MODEL`. You can also set `GROQ_FALLBACK_MODEL`.

```sh
python scripts/run_review.py --repo DarkKnight765/Autonomous_GitHub_Code_Review_Agent --pr 7 --dry-run --public --profile specialists
```

The command prints a summary and saves `review_pr7_results.json` locally. It reviews the latest revision of PR #7, which already includes the fixes. Change `--repo` and `--pr` to try another public pull request.

## Connect your own repository

The hosted service runs FastAPI and an embedded worker on Render with Neon PostgreSQL. The [demo](https://autonomous-github-code-review-agent.onrender.com/#demo) and [health report](https://autonomous-github-code-review-agent.onrender.com/health) are public. The GitHub App is private and only its owner can sign in to the live workspace. Follow the [setup guide](docs/setup_guide.md) to register your own app and connect a repository.

**Review limits.** AGCRA can miss issues in large files, dynamic calls or code outside the retrieved context. Check deletions and binary files manually. The review score summarizes reported findings. A high score alone cannot establish that a change is safe to merge.

# AGCRA · Autonomous GitHub Code Review Agent

AGCRA is a GitHub App that reviews pull requests when you open or update them. It uses Groq and LangGraph to check the diff against related code across the repository, then posts one review with inline comments and suggested fixes.

[**Explore the dashboard**](https://autonomous-github-code-review-agent.onrender.com/#demo) · [See a review on GitHub](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#pullrequestreview-6526450794) · [Live site](https://autonomous-github-code-review-agent.onrender.com/) · [Run locally](#run-locally) · [Deployment guide](docs/setup_guide.md)

![AGCRA demo dashboard showing sample review scores, severity breakdown and recent pull requests](docs/workspace.png)

Try **Fix checkout pricing → Files changed** to see the feedback alongside the code. The interactive demo uses sample data and resets when you reload. No sign-in required.

## A review in action

In [demo PR #7](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7), a checkout function called a pricing helper in another file. The example deliberately introduced two bugs.

| Code AGCRA flagged | What goes wrong | Fix |
| --- | --- | --- |
| [`pricing.py:9`](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#discussion_r5070759672) | `unit_price + quantity` returns 503 cents for three items priced at 500 cents each. | Multiply the price by the quantity to get 1,500 cents. |
| [`checkout.py:8`](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#discussion_r5070759669) | `subtotal(unit_price)` raises a `TypeError` because the helper requires a quantity. | Give `quantity` a default of `1` for single-item checkout. |

After the author [updated the helper](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7/files), the [follow-up review](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7#pullrequestreview-6526460584) reported no findings.

## Features

- **Cross-file analysis.** AGCRA retrieves related functions and callers, including code outside the diff. For Python, it can flag a signature change that breaks an unchanged caller and cite the caller's file and line.
- **Four specialist reviewers.** Groq models examine logic, security, performance, and test coverage separately. A second pass checks proposed comments against the changed line and surrounding code.
- **Repository rules.** Set a minimum severity, choose whether to include optional suggestions, and add guidance such as “Prioritize backwards compatibility for public APIs.”
- **Review dashboard.** Search by pull request, commit, or finding. Follow active reviews, inspect diffs with inline comments, and track score trends, severity, token usage, and feedback by repository.
- **Finding feedback.** Confirm issues, mark false positives, or dismiss comments. The dashboard shows how many findings have explicit ratings and what share of those were marked false.
- **Isolated Python checks.** For eligible changes in this repository, [GitHub Actions](.github/workflows/execution.yml) runs regression cases in disposable containers. The Render service verifies signed results and never executes pull request code.

## How it works

```mermaid
flowchart LR
    A["GitHub App"] --> B["FastAPI webhook"]
    B --> C["Review queue"]
    C --> D["LangGraph worker"]
    D --> E["GitHub review"]
    D <--> F[("Code index and history")]
```

1. **Receive the event.** When a pull request opens, leaves draft mode, reopens, or gets a new commit, FastAPI verifies GitHub's signature and checks the repository allowlist. The queue tracks jobs by repository, pull request, and commit to avoid duplicates.
2. **Build context.** The worker reads the exact commit under review. It combines identifier matches with vector search to find relevant code, then loads repository rules and prior feedback.
3. **Review and verify.** [LangGraph](src/review/graph.py) coordinates the four reviewers. AGCRA combines verified model findings with Python checks and any matching execution results, merges duplicates, and applies severity filters.
4. **Publish once.** Before posting, AGCRA checks that the pull request is still open and points to the reviewed commit. If a newer commit arrived, it skips the stale review. An incomplete model run cannot publish a clean result.

## Tech stack

| Layer | Technologies |
| --- | --- |
| GitHub integration | GitHub App, signed webhooks, PyGithub, GitHub REST API |
| API and workers | Python 3.12, FastAPI, Uvicorn, Pydantic, optional Redis and ARQ |
| AI review | LangGraph, Groq API |
| Code search | Python AST, Tree-sitter for JavaScript and TypeScript, pgvector |
| Storage | PostgreSQL on Neon, SQLite for local development |
| Dashboard | React, TypeScript, Vite, Tailwind CSS, shadcn/ui, Lucide |
| Data and charts | TanStack Query, Recharts |
| Deployment and automation | Docker, Render, GitHub Actions |

## Run locally

For the dashboard alone, follow the [frontend quick start](docs/setup_guide.md#frontend-development). To run a review from the command line, follow the steps below.

You can review a public pull request with Python 3.12 and a Groq API key. The dry run uses Groq quota and sends the diff and relevant code to Groq. It needs no GitHub token and posts no comments.

Clone the repository and install the dependencies in a virtual environment. In Windows PowerShell, replace the `source` command with `.\.venv\Scripts\Activate.ps1`.

```sh
git clone https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent.git
cd Autonomous_GitHub_Code_Review_Agent
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-prod.txt
```

Copy [`.env.example`](.env.example) to `.env` and set `GROQ_API_KEY`. Choose a primary and optional fallback model on your Groq account with `REVIEW_MODEL` and `GROQ_FALLBACK_MODEL`.

```sh
python scripts/run_review.py --repo DarkKnight765/Autonomous_GitHub_Code_Review_Agent --pr 7 --dry-run --public --profile specialists
```

The CLI prints a summary and saves `review_pr7_results.json` locally. It reviews the latest revision of PR #7, which already includes the fixes. To try another public pull request, change `--repo` and `--pr`.

## Where to start in the code

Follow a review from the [webhook](src/webhook/app.py) through the [queue worker](src/worker.py) to the [review graph](src/review/graph.py). The [dashboard](frontend/) displays the results. The [scripts](scripts/) cover app registration, a manual review and a local stack check.

[Isolated Python execution](isolated_worker/) runs in GitHub Actions. [Benchmark tools and results](benchmarks/) live separately. Neither directory is included in the Render image.

## Deployment and limitations

The hosted service runs FastAPI and an embedded worker on Render with Neon PostgreSQL. The landing page, demo, and [health report](https://autonomous-github-code-review-agent.onrender.com/health) are public. The GitHub App is private, and only the owner can sign in to the live workspace. Follow the [setup guide](docs/setup_guide.md) to connect your own repositories or run a separate worker.

AGCRA can miss defects in large files, dynamic calls, and code outside the retrieved context. Review deletions and binary changes manually. The quality score reflects the severity of reported findings. It cannot tell you whether a change is safe to merge.

[Benchmarks and known limitations](benchmarks/README.md) · [Automated checks](.github/workflows/tests.yml)

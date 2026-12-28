# AGCRA · Autonomous GitHub Code Review Agent

[Review console](https://autonomous-github-code-review-agent.onrender.com/) · [Service health](https://autonomous-github-code-review-agent.onrender.com/health) · [Setup guide](docs/setup_guide.md) · [Live review example](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7)

AGCRA follows a pull request across files and posts a single review on the commit it inspected. A private GitHub App receives PR events. Four LangGraph branches review logic, security, performance and tests using Groq. A verification step checks each proposed comment against the changed line and surrounding code.

## What a review looks like

[PR #7](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/pull/7) exercises two deliberately broken pricing modules. The app identified a subtotal using addition instead of multiplication and a missing quantity at the checkout call site. This is a controlled integration example.

Suppose a patch adds a required `currency` parameter to `quote_total(price, currency)`. An unchanged checkout module still calls `quote_total(99)`. The Python signature check can flag the changed declaration and cite the checkout file and line. Open the console as the owner to inspect the review, mark individual findings helpful or dismissed, and change repository rules for future reviews.

```mermaid
flowchart LR
    GH[GitHub App] -->|signed PR event| Web[FastAPI]
    Web -->|durable job| DB[(PostgreSQL)]
    DB --> W[Worker]
    W --> R[Head SHA index and retrieval]
    R --> L[Logic]
    R --> S[Security]
    R --> P[Performance]
    R --> T[Tests]
    L & S & P & T --> V[Verify and deduplicate]
    R --> A[Python caller and logic checks]
    A --> V
    GH -->|PR workflow| X[GitHub Actions]
    X -->|signed test result| M[Merge matching evidence]
    V --> M
    M -->|same open head| GH
    V --> DB
    UI[Owner console] <--> DB
```

- **Repository context** comes from the PR head tree, including unchanged files. Python AST and JavaScript/TypeScript Tree-sitter anchors guide chunking. Retrieval combines identifier overlap with a 384-dimensional vector. The hosted worker uses signed feature hashing and pgvector. A larger worker can use locally cached MiniLM weights. Render never imports or runs the PR code.
- **Isolated execution** runs separately on [GitHub Actions](.github/workflows/execution.yml) for eligible Python changes in this public repository. It follows imports to related tests and generates new cases from literal examples. Existing APIs require a passing merge-base test. New APIs can use an independent reference model and a passing control. Each execution finding must fail twice on the PR head at the same edited line. Render verifies the signed result before merging it into the review. [Worker status](https://autonomous-github-code-review-agent.onrender.com/api/execution/health) shows the most recent self-test.
- **Review quality** depends on the available context. Model candidates must match an added line and pass a second model call with confidence of at least 0.8 by default. Static checks cite incompatible calls to directly imported Python functions. The specialist pipeline also checks for dropped callbacks and exceptions, and for iteration errors hidden by a broad handler. Severity filters and a per-PR cap apply before publishing. The score is a severity heuristic.
- **Delivery** uses SQL uniqueness for delivery IDs and repository/PR/head combinations. A renewable lease and bounded retries recover interrupted jobs. The publisher checks the PR head, bot identity and commit marker before posting a combined review. Incomplete model runs do not publish a clean result.
- **Operations** include owner-only GitHub login, review history, score trends, model token counts, timing, index reuse, feedback and repository guidance. Dismissed titles become context for future prompts. Optional OTLP tracing and model rate estimates are configurable.

## Try it locally

Use Python 3.12 in a virtual environment. Copy `.env.example` to `.env` and supply a Groq key. The public demo reads GitHub anonymously. It uses inference quota and writes a local, ignored JSON file.

```sh
python -m pip install -r requirements-prod.txt
python scripts/run_review.py --repo DarkKnight765/Autonomous_GitHub_Code_Review_Agent --pr 6 --dry-run --public --profile specialists
```

Use a repository-scoped token and omit `--public` for authenticated reads. Keep `--dry-run` to prevent publication. The CLI supports `baseline` (single pass without retrieval), `single` (one reviewer with context), `specialists`, and `contracts` (static detection with a model-generated summary). The webhook defaults to specialists. Change `REVIEW_MODEL` and `GROQ_FALLBACK_MODEL` to switch models within Groq.

## Historical evaluation

[Stateful and property tests](benchmarks/properties/README.md) · [Cloud execution study](benchmarks/cloud/README.md) · [Isolated regression benchmark](benchmarks/regressions/README.md) · [Control flow and execution study](benchmarks/flow/README.md) · [Paired Groq benchmark](benchmarks/recall/README.md) · [Earlier study](benchmarks/README.md) · [Earlier measurements](benchmarks/RESULTS.md)

The [property checker](benchmarks/properties/README.md) generates short sequences of state changes, compares outputs with reference behavior, and validates newly declared APIs. It reproduced four earlier misses and passed on their upstream corrections. On **170 fresh changes**, both versions missed all 13 labeled defects and had one false alert on 157 comparison changes. Tests reached edited lines on 48 changes, up from 39. A separate sample of 107 changes with inferable contracts exposed a documentation mismatch and an overly broad iterator assumption. The latter now requires an explicit input contract.

On **111 changes selected after freezing the new detector**, generated tests and import-based test selection increased the number of changes exercised from **34 to 57**. Both versions missed all four labeled defects and raised **0 false alerts on 107 comparison changes**. In a separate 172-change development sample, four generated tests caught one additional defect. Both versions raised one false alert on 162 comparison changes. These [paired results](benchmarks/cloud/README.md) measure deterministic checks only.

On **170 previously unused Python changes**, running upstream tests in disposable Docker containers raised deterministic target recall from **0/12 to 2/12**, with zero false alerts on 158 comparison changes in both modes. Tests ran on both revisions for 125 changes. The hosted specialist checks traced objects and calls but added no detections on this sample. The [local runner](benchmarks/regressions/README.md#usage) also supports single-change dry runs.

The previous study traced Python branches and ran bounded checks on boundary inputs. In that study’s final 111 unseen source changes the deterministic checks missed all 7 known defects and raised no false alerts on 104 comparison changes. They caught 3 of 4 unreachable-code issues in a separate targeted sample. The [study](benchmarks/flow/README.md) reports coverage, an earlier false alert and the limits of these results.

We reviewed **114 historical Python changes across six projects** using a compact Groq logic benchmark. One correction duplicated an earlier merge. On the 113 fresh changes, adding Python checks to the same verified model decisions raised target recall from **1/18 to 3/18**, with **3/95 controls flagged incorrectly** in both versions.

Both additional detections came from deliberately selected exception cases. On 16 other defects both versions caught one. Six verifications required a second Groq model. The report includes the results with those cases excluded. The study isolates the logic checks and does not establish production-wide accuracy.

The earlier benchmark covers **32 real Python source patches from four libraries**. It isolates the logic reviewer and its verifier. Eight pairs connect a known defect to a later correction. A separate sample of 16 accepted changes tests false alarms.

In the original 120B run, the verifier retained one of eight target defects and flagged one of eight corrected patches incorrectly. The 20B comparison model flagged two of 16 additional controls incorrectly. The small sample and low recall make these development measurements unsuitable as overall accuracy claims. The report separates models, incomplete runs and uncertain findings.

Owners can mark a finding **Correct**, **False positive**, or **Dismiss** in the console. The dashboard shows the false share among explicit ratings and the count rated. Dismissals do not enter that fraction. This measures feedback on comments, while the benchmark also measures how often a corrected patch receives a false alarm.

## Reproduce the checks

```sh
python -m pip install pytest pytest-asyncio
python -m pytest -q
python -m scripts.benchmark
python -m scripts.benchmark --profile no-context
python -m scripts.score_history --check
python -m scripts.score_recall --check
python -m scripts.score_flow --check
python -m scripts.score_regressions --check
python -m scripts.score_cloud --check
python -m scripts.score_properties --check
```

The [offline benchmark](scripts/benchmark.py) generates 12 call/signature patterns under 10 different module and function names. It contains 60 breaking and 60 compatible cases, including keyword-only arguments, aliases, optional parameters and unrelated imports. The scorer checks the inline location and caller citation.

| Static check | True positives | False positives | Missed breaks | Clean cases correctly ignored |
| --- | ---: | ---: | ---: | ---: |
| With retrieved callers | 60 | 0 | 0 | 60 |
| Callers withheld | 0 | 0 | 60 | 60 |

These are synthetic regression cases for one Python rule. They do not measure general LLM precision, production bug detection, or performance on 120 independent pull requests. To inspect the combined pipeline on a small sample, run `python -m scripts.benchmark --profile specialists --limit 2`. This uses model quota and the same narrow scoring rule.

## Deployment and limits

The Render service runs FastAPI and an embedded worker backed by Neon Postgres. The [setup guide](docs/setup_guide.md) also covers local SQLite and a separate Redis/ARQ worker. The GitHub App and dashboard are private. The landing page and health report are public.

The index examines up to 350 eligible files, 100 KB per file and 4 MB total by default. Only the top four passages per file are retrieved. Dynamic dispatch, imports split across snippets and long files can hide callers. Deletions and binary changes require manual review. Model output can be wrong. Free services may sleep or throttle requests, so the review may arrive late. Check the job status and GitHub delivery history when diagnosing a missing review.

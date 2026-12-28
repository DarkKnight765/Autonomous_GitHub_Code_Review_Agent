# Control flow and execution benchmark

**The general recall goal is still open.** On the final 111 unseen patches, the deterministic baseline and the expanded reviewer each detected 0 of 7 prespecified defects. Both produced 0 false alerts on the other 104 changes. With so few positives, the 95% Wilson interval for recall spans 0–35.4%. The interval for the comparison false-alert rate spans 0–3.6%.

This study isolates the Python checks in specialist verification. It measures the incremental effect of enabling flow analysis with an empty list of model findings in both arms. It does not estimate Groq recall, production precision or the false-positive rate of a full PR review. A separate compact Groq pilot stopped after incomplete responses and rate limits. It contributes no scores.

## Results by evaluation stage

Each row counts distinct changes. A target counts once even if it produces several findings. An abstention on a target counts as a miss. The previous deterministic checks produced no findings in these sets.

| Stage | Changes | Target hits | Comparison changes with false alerts | Changes with a completed reviewer probe |
| --- | ---: | ---: | ---: | ---: |
| [Development replay](cases.json) | 120 | 3/16 | 0/104 | 16 |
| [First blind pass, before correction](initial.json) | 175 | 5/8 | 1/167 | unavailable |
| [Same set, final development replay](holdout.json) | 175 | 6/8 | 0/167 | 110 |
| [Seven new libraries](confirmation.json) | 124 | 0/12 | 0/112 | 0 |
| [Final fresh evaluation](extension.json) | 111 | 0/7 | 0/104 | 57 |
| [Separate reachability challenge](targeted.json) | 5 | 3/4 | 0/1 | 0 |

There are 535 distinct review revisions. The 175-case rerun adds no new samples. The column for completed probes includes concrete exceptions and parent executions. Structural proofs can succeed even when execution abstains. Do not pool the enriched and broad samples into a single accuracy figure.

* The original exploratory run on 120 changes caught 0/16. After development, three counterexamples exposed incorrect splitting, joining and palindrome handling. Those are development results.
* The first blind sample combined 169 patches with reference results and six deliberately selected reachability problems. The reviewer found two of three bypassed behaviors and all three redundant statements. It missed both preidentified algorithm failures. A [cyclic sort recommendation](https://github.com/TheAlgorithms/Python/commit/44cf167175cf2a53080006dbedd40b5f5343ef18) counted as false because duplicate inputs were outside the function's domain. The [upstream correction](https://github.com/TheAlgorithms/Python/commit/c2318ab6) requires rejecting duplicates. The revised checks abstain on constrained sort domains and no longer recommend sorted output for a repeated loop state. The rerun also caught the remaining unreachable branch.
* The reviewer found an additional [comb sort counterexample](https://github.com/TheAlgorithms/Python/commit/38dbaef5f547819d8ebdd9456f4ad61a82f31e04). An independent CPython check reproduced `[0, 2, 1, 3, 4, 5, 6]` for `[6, 1, 2, 3, 4, 5, 0]`. This permutation was outside the original reference suite. The ledger marks the finding as **other**, leaving the recall denominator unchanged. A related algorithm appeared in development.
* The first seven-library run used reviewer digest `9ff1965e1bf2c5a3818cd3985b93e5ad60cc2dfbe4d5e44941df248a685a65d3`. It analyzed functions on 80 changes, but completed no probes. After adding literal defaults, comparison hints and opaque arguments, the same 124 cases still produced zero completed probes and the same scores. External objects, imported dependencies and large files limit this approach.
* The final 111 were reserved for the expanded reviewer. It analyzed functions on 101 changes, completed 390 probes across 57 changes and abstained on 259 attempts. The misses include a singleton bucket-sort division by zero, negative source indexing, mixed-width text and library-specific state. Next work should prioritize trusted test inputs for object-heavy code, support for compatible signatures across revisions and bounded nested collections.
* The last five changes were selected specifically for unreachable statements. Findings covered a bypassed translation and two stale return patterns, including three guards in one Pillow patch. The missed statement was a stale print. The closure control uses dead code intentionally. These structural findings do not establish that changing behavior is desirable.

## Sources and labeling

All cases use public, forward Git changes against the first parent. Each manifest identifies a repository, full commit and one changed source path. Visit `https://github.com/<repo>/commit/<sha>` for provenance. Only the source diff and its head context are passed into the reviewer. Tests, corrective commits, labels and commit messages stay outside the reviewer. Unseen means unused in previous AGCRA benchmark runs, with new revision IDs. Related functions, revisions and repositories can recur. No claim is made about model pretraining.

1. Development patches come from TheAlgorithms, keon, pydash, toolz, boltons and NetworkX. The first 175 include pygorithm. Reference samples require a modified function body and usable tests. Identical selected function bodies were deduplicated. For the reachability cases, a separate Git text search selected adjacent exits and statements for manual inspection.
2. For the 124 library changes, later corrective diffs with tests were traced back to the commits adding the affected statements. Manually checked contracts are in the manifest. Comparison changes come from tqdm, Rich, attrs, pytest, Matplotlib, Pillow and pandas. We sampled 16 per library in SHA-256 order using the seed `agcra-confirm-v1:` followed by the revision. We required small executable edits accompanying test changes and excluded syntax-only rewrites and previously selected revisions.
3. The final 111 contain 91 new function revisions with 885 independent checks, six additional defects linked to upstream fixes and tests, and two more comparison changes per library. The original 169 reference samples had 2,456 checks. A reference failure requires a passing parent when the function already exists. The worker uses literal examples or independent standard-library behavior such as ascending order. Git-linked labels use manual source and test inspection. We did not run the full upstream test suites.
4. The last five come from a separate text search in the seven libraries. Exclusions included prose, Python 2 syntax, build scripts and a repeated closure implementation. We count objectively unreachable statements separately from claims about intended behavior.

A comparison patch can still contain an undiscovered bug. The comparison rate counts changes receiving an adjudicated false alert, with no assumption that every unflagged patch is bug-free. Reviewed labels are in [the ledger](decisions.json). The original blind alerts remain in [their own archive](initial.json). The CI gate verifies the frozen reviewer, case manifests, coverage of every revision, decisions and score limits. It does not perform a live review.

## Reproduction

Run from the repository root with the production Python dependencies installed. No GitHub or Groq token is needed.

```sh
python -m benchmarks.tools.score_flow --check
python -m benchmarks.tools.score_flow --fetch --check
python -m benchmarks.tools.score_flow --replay --check
```

The first command audits the archive offline. The second fetches the pinned Git objects into ignored bare repositories under `data/paths` and replays them. The third uses the local cache. The final replay compares each line, diagnosis, explanation and coverage count with the ledger. The original blind archive preserves outputs and a reviewer fingerprint only.

Production interprets a restricted Python AST over primitive values. It cannot import or invoke arbitrary PR code. Unsupported operations, incomplete patches and exhausted budgets cause abstention. The separate reference worker compiles filtered function definitions only inside an opt-in disposable Linux container. It has no network, host mounts or credentials, runs as a numeric non-root user and has resource limits. The worker is excluded from the production image. With a populated Git cache, Docker and the recorded Python image available locally, run the following command.

```sh
python -m benchmarks.tools.score_flow --oracle --check
```

The reference run used `python:3.12-slim` at `sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76`. It repeated 3,341 prespecified checks and the one post-review comb sort example. The launcher disables automatic image pulls.

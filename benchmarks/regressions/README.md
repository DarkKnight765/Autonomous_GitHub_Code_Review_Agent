# Isolated regression benchmark

The Docker-assisted reviewer detected **2 of 12 target defects** across 170 previously unused Python changes. The previous deterministic reviewer and the hosted checks each detected 0 of 12. All three modes produced **0 false alerts on 158 comparison changes**. With only 12 targets, the 95% Wilson interval for 2/12 spans 4.7–44.8%. With zero observed false alerts the upper bound is 2.4%. This study cannot establish that the production false-positive rate stayed constant.

| Review mode | Target hits | Misses | Comparison changes with a false alert | Other valid findings |
| --- | ---: | ---: | ---: | ---: |
| Previous deterministic checks | 0/12 | 12 | 0/158 | 1 |
| Plus object, test and caller analysis | 0/12 | 12 | 0/158 | 1 |
| Plus isolated pytest execution | 2/12 | 10 | 0/158 | 1 |

Only the last row runs upstream Python. The hosted specialist pipeline can interpret small tests and check bindings, but no native execution is enabled on Render. Its restricted interpreter completed no paired assertions in this corpus. These results isolate the deterministic changes. They provide no estimate of Groq or complete production PR recall.

## Evidence

* A [lazy import change in more-itertools](https://github.com/more-itertools/more-itertools/commit/cac460f2da8a7f31e1f37973e50f11aefd218804) broke six callback iterator tests. They all passed after [the upstream import correction](https://github.com/more-itertools/more-itertools/commit/519fa74123cf6f5d429f84a87efc9077a3ce663e).
* A [Rich padding change](https://github.com/Textualize/rich/commit/fa25b2866b6adfd689df451571e745498a55fbf1) combined padding and line breaks. The original console test failed twice and passed with [the upstream repair](https://github.com/Textualize/rich/commit/6219973839570ac92b74cf5e379182c6cf65abae).
* Both versions flagged an [unreachable second return in python-semanticversion](https://github.com/rbarrois/python-semanticversion/commit/b923dfcdf9ea32072d49ff9f1527d8826327aef4). This is marked **other**. It was outside the predefined target list.

Seven failures represent two defects. A failing test identifies an executed line, which may differ from the root cause. Tests for the later fix enter verification only after detection. No future tests are supplied to the reviewer.

## Sample and limitations

The [manifest](cases.json) lists 170 distinct non-merge commits, each with one selected module and a set of test paths. All are public, forward changes against a first parent. "Unseen" means unused in the project's earlier benchmark manifests. Projects and code families recur. The study was open-label during curation. It is not a double-blind trial.

We scanned Git history for small Python changes with executable edits. We inspected 64 candidates where a subsequent fix touched a newly added line. Twelve had specific defect contracts traceable to subsequent corrections. We excluded known revisions, reference corrections, duplicate patch fingerprints and irrelevant edits. Comparison candidates were ordered by the SHA-256 digest of `agcra-isolation-v1-` followed by the commit SHA. We selected up to 12 per project and chose existing tests by package/module name, test edits and identifier matches. Sources include cachetools, semver, python-semanticversion, more-itertools, toolz, boltons, pydash, humanize and Rich.

The first 120 changes contained all 12 targets and 108 comparisons. The initial Python 3.12 setup paired tests for 57 changes and found both regressions. Adding support files, local package metadata, additional pinned test dependencies and an offline Python 3.9 fallback raised this to 89, with the same two findings. We extended the comparison sample by another 50 unused commits to obtain over 100 changes with paired tests. These added 36 paired changes and no findings. The extra comparisons do not increase the recall denominator.

| Execution coverage | Count |
| --- | ---: |
| At least one comparable parent and head test | 125/170 |
| At least one test reaching edited code | 85/170 |
| A test reaching an edit and more than one named function in the module | 74/170 |
| Comparable pytest node IDs across revisions | 15,616 |
| Comparable test executions reaching added lines | 1,144 |
| Repeated failures on changed lines | 7 |

A test is comparable if it passes on the parent and passes or fails on the head. We count test IDs per change, so the same upstream test may run on multiple commits. Tracing covers the test call phase. A red test must execute an added line and fail again at the same trace anchor in a second fresh pair. An error collecting the suite, a missing dependency, a timeout, an expected failure or a broken parent provides no evidence. There were 45 changes without usable pairs. All target abstentions counted as misses. Existing tests do not cover every input, particularly keyword receivers, iterator edge cases and object state transitions. The [decision ledger](decisions.json) records per-change coverage, evidence and adjudication.

## Usage

Specialist reviews check direct caller compatibility and interpret simple assertions, literals, plain constructors, method calls, field changes, helper functions and limited dataclasses. Only explicit imports or directly resolved calls are followed. The hosted service never runs pytest or imports contributor code. The optional offline runner uses Docker and local Git objects only. It does not post comments, install the target project or send code to a model.

Build the test environments once, from this repository root, on a machine with Linux containers. Only the benchmark's older snapshots require the legacy image. The build downloads pinned Python tooling. Runtime uses no network.

```sh
docker build -f isolated_worker/regression.Dockerfile -t agcra-regression:2 .
docker build -f isolated_worker/regression.Dockerfile --build-arg PYTHON_IMAGE=python:3.9-slim@sha256:2d97f6910b16bd338d3060f261f53f144965f755599aab1acda1e13cf1731b1b -t agcra-regression:legacy .
python -m benchmarks.tools.score_regressions --check
python -m benchmarks.tools.score_regressions --fetch
python -m benchmarks.tools.score_regressions --replay --check
```

The check command audits archived evidence and code fingerprints offline. Fetch populates bare repositories under ignored `data/paths`. Replay runs tests and compares the results to the ledger. The older Python 3.9 runtime is used only for 17 historical changes. For a single dry run, pass the repository path, full revision, package name, module path and test paths.

```sh
python -m isolated_worker.isolated_tests data/paths/Textualize/rich fa25b2866b6adfd689df451571e745498a55fbf1 rich rich/padding.py tests/test_padding.py
```

This example returns status 1 for a finding. Status 2 signals no comparable tests, and 0 means no confirmed finding in the selected tests. Each revision runs as a numeric non-root user in a separate disposable container with a read-only filesystem, temporary memory-backed workspace, no host mounts, no attached credentials, no network, no capabilities and bounded resources. Only selected Python files and supporting modules are copied. A local version placeholder allows package metadata lookups. Version-sensitive behavior and packages requiring build steps can differ from full installations. Treat test output as untrusted. Run only on a dedicated Docker host suitable for untrusted code.

# Stateful testing and new Python APIs

**The checker reproduced four earlier defects. It missed all 13 independently selected defects.** The main obstacle was applicability. Only one of the 13 target changes had an edited line reached by an accepted property check. That check did not expose the defect. We saw no extra false alerts on the 170 fresh revisions.

[Cases and upstream revisions](cases.json) · [Per-change results and decisions](decisions.json) · [Scorer](../../benchmarks/tools/score_properties.py) · [Hosted replay](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/actions/workflows/property-benchmark.yml)

## Previously unused changes

We froze the generator and its test protocol in [f559a07](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/commit/f559a0775ac80a2e403d5c8caa436553115f1f05) before selecting these changes. The baseline runs the existing deterministic checks, automatic dependency-based pytest selection, individual retries and example transformations. The enhanced arm keeps those decisions and adds contract violations. No Groq inference, PR posting or developer feedback was used.

| Sample | Labeled defects caught, before → after | Comparison changes with a false alert | Changes with a test reaching edited lines |
| --- | ---: | ---: | ---: |
| 117 changes in 11 Python libraries | 0/10 → 0/10 | 1/107 → 1/107 | 25 → 26 |
| 53 changes in three algorithm repositories | 0/3 → 0/3 | 0/50 → 0/50 | 14 → 22 |
| All 170 fresh revisions | 0/13 → 0/13 | 1/157 → 1/157 | 39 → 48 |

The historical [Toolz memoization edit](https://github.com/pytoolz/toolz/commit/8a48ebe3854e94e0ecbd1b2135cdf89b3b19055b) added a call to `inspect.getargspec`. Two tests failed in the Python 3.12 image but passed in the Python 3.9 image. We conservatively count that environment mismatch as a false alert in both versions.

The new tests reached edited lines on nine library changes and 17 exercise changes, including nine changes with new or extended APIs. The remaining coverage came from existing checks. One or more tests executing a line cannot establish correctness. The nominal 95% Wilson interval for 0/13 recall reaches 22.8%, and for 1/157 false alerts spans roughly 0.11–3.52%. The small, related samples limit generalization.

## Additional applicability sample

We then sampled **107 further library changes** with at least one inferable contract. This sample tests how often planned checks run and whether they produce noise. We did not prelabel any target bugs in this sample, so its recall is undefined. It is excluded from the table above.

- Of 162 plans, 135 input variants reached edited lines on 64 changes. Combining them with earlier tests increased the number of exercised changes from 68 to 76.
- The frozen checker incorrectly assumed that [a slicing function](https://github.com/more-itertools/more-itertools/commit/3bcb05632515a4bcbb0839d375080bcb67450d48) accepted arbitrary iterators. Its docstring mentioned them only to recommend another function. The first run had one additional false alert in 107 changes. The final filter requires affirmative evidence for the specific parameter and suppresses this finding. Both rejected witnesses remain in the ledger under `withheld`. This is a development correction on that sample. The filter left all 170 main-sample decisions unchanged.
- [Boltons documented inconsistent outputs](https://github.com/mahmoud/boltons/commit/66cfa22d1771cac79f865ec6de3ce99020f524de) for the default and an explicit range start of zero. The worker reproduced the discrepancy. Upstream corrected the [first example](https://github.com/mahmoud/boltons/commit/009c842fb8b874494a1dcf840b1c7ea725684e43) and [additional examples](https://github.com/mahmoud/boltons/commit/968a62eb35c1b126f48c704bdf17a9af78ce1c9e). This is a valid documentation finding outside the behavioral defect count.

## Development checks

These four [prior misses](../cloud/README.md#frozen-misses) guided development. All four now fail on their historical revisions and pass on their later upstream repairs. We count each defect once, even when two inputs reproduce it.

| Earlier change | What the checker verifies |
| --- | --- |
| Rich display cells | Mixed-width text split at each valid cut preserves both widths. Each input shape has its own parent comparison. |
| Boltons grouping | The newly documented list-key option produces the example result with a one-shot iterable. |
| More Itertools cursor | Reading, seeking back, reading and seeking relatively agrees with a reference cursor. |
| More Itertools strict zip | Unequal lengths must be rejected regardless of operand order. The previous benchmark's description was corrected after verifying both revisions. |

## How a finding is accepted

The controller uses Python syntax trees and bounded literal examples. It never evaluates documentation expressions or imports the target. The [test template](../../isolated_worker/property_runtime.py) runs only in disposable containers during review. It generates finite input families deterministically, including repeated values, unequal lengths, mixed-width strings and valid operation sequences. Reference models include a deque, a dictionary, an integer cursor and sorted input. Generation is capped at 12 plans per module.

Each finding requires a successful ordinary example and the same failed property, input variant and changed-line anchor in two fresh runs. Existing APIs must pass the control and property on the parent. Newly declared APIs can be checked against a reference model or an explicit example without a parent implementation. A narrowly supported new option requires a new documented example, a skipped old control and a successful new control. Unsupported preconditions, missing dependencies, unrecognized exceptions and timeouts yield no evidence. Example mismatches are reported separately so the reviewer can check the documentation.

## Selection and limitations

We scanned local public Git histories for small Python edits. We removed previous benchmark SHAs, duplicate patch digests, sensitive modules and routine maintenance. Eligible comparison edits were ranked by SHA-256 of `agcra-f559a07-v1:` plus the commit ID with project caps. Target selection used line history linking added code to a later correction and inspection of the relevant changes and tests. The additional sample used a separate ranking prefix, `agcra-laws-2:`, and required a plan before execution. The manifest pins the selected changes.

These are forward commits with one focal module. Libraries and educational repositories are separated. Later commits are for adjudication only. Labels are manual and incomplete. All targets remain in the denominator even if there is no runnable test. The next useful work is to infer contracts for more object types and callback lifecycles, then check them on a fresh set. Relaxing the repeatability requirement would leave the coverage problem unresolved.

## Reproduce

Run the archive checks with the project requirements installed. For executable replay, build the [standard Python 3.12 image](../regressions/README.md#usage) on a Docker host suitable for untrusted code. The commands that use `--fetch` download pinned public Git objects. Only `--replay` runs upstream code.

```sh
python -m benchmarks.tools.score_properties --check
docker build -f isolated_worker/regression.Dockerfile -t agcra-regression:2 .
python -m benchmarks.tools.score_properties --check --fetch --replay
python -m benchmarks.tools.score_properties --development --fetch --replay
```

The hosted replay uses four disjoint shards. It verifies the test inputs, all prior findings, property results and withheld candidates. It records changes in older test coverage separately. The development command also verifies the four later repairs. Historical runs have no live PR deadline. Live checks share the GitHub worker's time budget.

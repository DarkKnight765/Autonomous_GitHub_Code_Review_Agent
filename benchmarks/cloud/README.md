# Generated regression tests and cross-file execution

**The new checks exercised more changes. A general recall improvement remains unproven.** After freezing the detector at [3df8f87](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/commit/3df8f87b0c502e2fc4bc35470c17b214dcf28bd1), we selected 111 more public Python changes. The added checks exercised edited lines on 57 changes, up from 34. Both versions missed the four documented defects. Neither flagged any of the 107 comparison changes incorrectly.

[Case manifest](cases.json) · [Decisions and test evidence](decisions.json) · [Hosted replay](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/actions/runs/52271912232) · [Scoring code](../../benchmarks/tools/score_cloud.py)

## Paired results

The baseline combines the deterministic reviewer with its existing upstream pytest checks. The enhanced arm retains those decisions and adds tests selected through imports and newly generated regression cases. The measurements exclude Groq inference, review publication, network latency and user ratings.

| Sample and arm | Target defects found | Comparison changes with false alerts | Changes with comparable tests | Changes reaching edited lines |
| --- | ---: | ---: | ---: | ---: |
| Frozen, baseline | 0/4 | 0/107 | 62/111 | 34/111 |
| Frozen, enhanced | 0/4 | 0/107 | 82/111 | 57/111 |
| Development, baseline | 0/10 | 1/162 | 111/172 | 74/172 |
| Development, enhanced | 1/10 | 1/162 | 126/172 | 94/172 |

We count each change once per metric. A test is comparable when it passes on the parent and either passes or fails at the head. A repeated regression must pass on the parent and fail on the head at the same added-line anchor in two fresh pairs of containers. The anchor is the last edited line reached by the failing test during its call phase. It can differ from the root cause. An import error, timeout, skip or unexercised branch supplies no positive evidence. All 29 frozen and 46 development changes without comparable tests remain in the denominators.

| Evidence | Frozen | Development |
| --- | ---: | ---: |
| Original test pairs | 8,304 | 18,098 |
| Additional dependency-selected pairs | 2,691 | 7,807 |
| Generated probes | 361 | 445 |
| Comparable generated pairs | 277 | 281 |
| Generated pairs reaching edited lines | 162 | 196 |
| Changes with additional suites selected | 86 | 127 |
| Changes with a comparable additional suite | 40 | 66 |

These tables use the original local Docker run. The first hosted replay matched every alert across all 283 revisions. It collected 38,715 comparable test pairs on 209 changes, versus 37,458 pairs on 208 locally. Two More Itertools snapshots differed. Individual local reruns of `4348a0e` and `7df0f55` recovered 627 and 630 original test pairs respectively. The [second hosted replay](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/actions/runs/52272892493) reproduced all original local counts exactly. The reason for the variability is unconfirmed. Both hosted runs matched the same findings.

The counts sum test IDs within each change. An upstream test can recur across revisions. The 95% Wilson intervals on frozen target recall and comparison false alerts extend to 49.0% and 3.5% respectively. In development the intervals were 1.8–40.4% for enhanced recall and 0.11–3.41% for false alerts. Related commits and purposive selection limit how far these numbers generalize. A sample with zero additional false alerts cannot establish a zero population rate.

## What was detected

In [Toolz topk](https://github.com/pytoolz/toolz/commit/bf54b0dcb1ad762a9c1770e53512da0cc199beec), a valid key such as zero or an empty string was treated as absent. Changing both the field names and the selector in an ordinary example exposed the error. Four tests failed at the same line. All four passed again on the [upstream correction](https://github.com/pytoolz/toolz/commit/dd87e4f20f6ef591a57f3d28f43c1d1eb1318794). This is one development detection. The worker now uses it as a self-test.

The original tests in both arms also exposed an unrelated [Toolz dissoc regression](https://github.com/pytoolz/toolz/commit/a6665b1ea02c266c4412d1a310a300994e953409). It remains a separate valid finding outside the target count. Both arms raised a false alert on a [Semver precedence change](https://github.com/python-semver/python-semver/commit/9c96ff62e1f8556800fd108765b7634fee667772). An old assertion expected build metadata to affect ordering after the deliberate change. More test suites improved coverage but produced no extra confirmed diagnoses.

### Frozen misses

| Change and later evidence | What the available tests missed |
| --- | --- |
| [Rich split_cells](https://github.com/Textualize/rich/commit/3a6c86efc3da3ef4abaf1ad41b5f10f79b6abaeb) · [repair](https://github.com/Textualize/rich/commit/4f40703e4fa01a749b306b2161a425a314b85606) | Existing tests reached the edit. Generation did not construct mixed-width segment objects or vary cut positions. |
| [Boltons bucketize](https://github.com/mahmoud/boltons/commit/4a2567c79da481de5199fc7982e5a6a61a928e5d) · [repair](https://github.com/mahmoud/boltons/commit/6270b5e35ed902859df6188970eec5bee5ab73d1) | Iterator probes ran. The new list-key mode lacks a comparable working parent for the affected input. |
| [More Itertools relative_seek](https://github.com/more-itertools/more-itertools/commit/b63055332f8af7c907c83e12c3eabf5e189faf47) · [repair](https://github.com/more-itertools/more-itertools/commit/080fb1397fc06cb6e0f84a769ef5adec8d47c869) | The method was new. A sequence of seeks within cached input needs a cursor model. |
| [More Itertools zip_broadcast](https://github.com/more-itertools/more-itertools/commit/0926631dee33163aa39ff2ce30882ea38be48a1a) · [repair](https://github.com/more-itertools/more-itertools/commit/395bdfc00db80a36b36662a3bddf1f453289adf6) | Strict mode must reject unequal lengths even when the longer input comes first. |

The original description of the last target confused strict mode with normal truncation. The original revision and the repair both terminated correctly with a finite and an unbounded input. Only the repair rejected a longer first iterable under `strict=True`. The corrected description leaves the original findings and denominators unchanged.

A promising next experiment is to generate short method sequences and check explicit invariants, such as preservation of display width or cursor position. New APIs need a reliable oracle independent of parent success. Keep these changes as regression fixtures and use a fresh sample for any future accuracy estimate.

## Sample construction

- **Development** covers 172 distinct forward changes in eight libraries. We inspected candidate fixes and some source during design. Ten targets link edited lines to later corrections and tests. The other 162 include 112 sampled edits and 50 changes touching two to four production modules. We ranked eligible comparison revisions by SHA-256 with the prefixes `agcra-cloud-1:` and `agcra-multiple-1:` and limited representation per project.
- **Frozen** covers 111 further forward changes from six of the same libraries. After the detector was committed, we ranked small executable edits using `agcra-frozen-3df8f87:` and selected 18 per library. A separate search for later fixes and tests identified one target in these 108 and three additional targets. We checked correction diffs and line history. This is a held-out set by revision, with related projects and manual labels. There was no independent adjudicator.
- **Inputs** use an immutable parent and head, one focal module per change, the surrounding Python package and the same head assertions on both sides. The baseline test list uses module and test filename matches. The new arm adds up to three suites via reverse imports. Only source, tests and literal examples at the time of the change guide generation. Later repairs are reserved for labeling and confirmation. Prior benchmark SHAs and duplicate patch digests are excluded.
- **Limits** include a bias toward small library changes, reused project families and incomplete ground truth. Comparison revisions can contain real bugs. The false-alert metric counts changes containing an incorrect finding. It does not assume every comparison change is clean.

## Live worker

The [execution workflow](../../.github/workflows/execution.yml) runs on a standard GitHub-hosted Ubuntu runner for this public repository only. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) covers the free public-repository allowance. The job reads the trusted main branch, locates the open PR, fetches pinned Git objects, and compares the merge base with the PR head. It does not check out the PR, load PR artifacts or install its dependencies. The project image uses dependencies from main.

If a batch of two or three application test files yields no comparable tests, the live worker retries each file separately within the remaining budget. A missing import in one test can otherwise block the other tests from loading. This operational change came after the study. On a separate [local replay of the 62 affected batches](retries.json), individual retries recovered 103 development and 128 frozen test pairs with no repeated failures. Those 231 pairs are excluded from the main tables. The additional check allowed each retry to finish without the PR deadline.

The worker considers up to three modified Python modules and checks a 90-second budget between modules. It follows up to three import edges, examines up to 28 candidate test paths, and selects up to three suites per module. In live reviews these suites are selected automatically. The benchmark also includes the pinned baseline test list to measure incremental value. Generation is limited to 24 probes per module. Rules cover one-shot iteration, record-field renaming, and selected zero, empty and singleton inputs.

Each test batch runs as a non-root user with a read-only filesystem, a temporary memory-backed workspace, no network, no host mounts, no credentials and bounded memory, CPU, processes and wall time. The controller sends only a small result with counts and anchors. Render verifies the [GitHub OIDC identity](https://docs.github.com/en/actions/reference/security/oidc), the workflow and the digest of the exact report. Only matching repository, PR, base, head and added-line evidence can enter the specialist review. If a report is unavailable after 105 seconds, the reviewer proceeds with the other checks. A late result cannot amend the published review. The [status endpoint](https://autonomous-github-code-review-agent.onrender.com/api/execution/health) describes the self-test. A self-test does not post a review.

## Reproduction

With the project requirements installed, audit the archived evidence offline with `python -m benchmarks.tools.score_cloud --check`. This validates fingerprints, denominators and adjudications without running upstream code. To rerun the study on a dedicated Docker host, build both images from the [runner instructions](../regressions/README.md#usage), then run the following commands.

```sh
python -m benchmarks.tools.score_cloud --fetch
python -m benchmarks.tools.score_cloud --replay --check
```

The benchmark uses Python 3.12 and a separately pinned Python 3.9 image for ten legacy development snapshots. The [replay workflow](../../.github/workflows/cloud-benchmark.yml) splits the manifest across four hosted jobs. Each job checks source patches, test routes, generated code digests, previous findings and repeated failures. Loss of all comparable pairs in a previously covered suite fails replay. Other coverage drift is recorded in the job metrics. Neither scoring nor replay requires a Groq key or posts a review.

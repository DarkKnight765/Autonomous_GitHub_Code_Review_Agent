# Historical review benchmark

From the repository root, run `python -m benchmarks` to run the seven offline checks used in CI. This checks saved evidence and scores without using Groq quota, fetching upstream code or posting reviews. Individual studies have their own replay commands under [tools](tools/).

The original decision files keep their recorded source fingerprints. [Offline scoring](tools/provenance.py) recognizes four exact before-and-after pairs for the package move and removal of unused model providers since [81e2b5f](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/commit/81e2b5f12b0491d3d5a8b52a968c7dfc4d5acd8a). A later change to the fingerprinted code requires a fresh audit. Resuming a model run still requires its exact original version.

[Stateful tests and new API validation](properties/README.md) compare the old and new deterministic checks on 117 library edits and 53 algorithm-repository edits, with a separate 107-change applicability sample.

[The cloud execution study](cloud/README.md) measures generated tests and cross-file test selection on 172 development changes and 111 further changes selected after the detector was frozen. It separates coverage from defect recall and includes a GitHub Actions replay.

[The isolated regression study](regressions/README.md) compares the previous deterministic reviewer, the hosted object and caller checks, and optional local pytest execution on 170 new changes.

[Control flow and execution benchmark](flow/README.md) covers 535 unique changes, including a 111-change blind evaluation and a separate reachability challenge.

**[Paired benchmark on 114 commits](recall/README.md)** compares the same verified Groq decisions with and without the new Python checks. It separates targeted cases, reports false alarms and links each defect to its upstream correction.

[Results and uncertainty](RESULTS.md) · [Paired revisions](regressions.json) · [Separate controls](holdout.json) · [Finding ledgers](runs/)

How often does the logic reviewer spot a defect that maintainers later fixed? How often does it raise a false alarm on a change that passed upstream review?

## Study design

The development set has eight historical Python defects and eight subsequent fixes in Humanize, Babel and More Itertools. A second set contains 16 upstream changes, including Arrow, selected before running the revised reviewer on them. These additional controls include both fixes and accepted behavior changes. There are 32 distinct source patches. No synthetic bugs were injected.

Each case pins a Git object and a source path. The harness uses that file's diff against the first parent of the commit, so a commit within a PR can be narrower than the full PR. The reference is the later correction and its test changes. We inspect that evidence separately. The runner never executes, imports, or checks out the upstream project. It sends only the chosen source patch and bounded head context to Groq. The reviewer never receives the expected label, PR title, future fix, issue text or reference tests. Comments already present in the code remain visible.

This isolates the production logic specialist, line anchoring, verification and aggregation. It omits cross-file retrieval, other reviewers, summaries, feedback and publication. Results describe this isolated path. Case selection is purposive, and public changes may be in model training data. The later tests are evidence of the intended behavior, not a proof that a patch is bug-free.

### Reference changes

| Behavior | Source revision | Correction and tests |
| --- | --- | --- |
| Single-byte formatting | [Humanize #226](https://github.com/python-humanize/humanize/pull/226) | [#250](https://github.com/python-humanize/humanize/pull/250) |
| Small precision values | [Humanize #22](https://github.com/python-humanize/humanize/pull/22) | [#159](https://github.com/python-humanize/humanize/pull/159) |
| Context-specific translations | [Babel #831](https://github.com/python-babel/babel/pull/831) | [#1428](https://github.com/python-babel/babel/pull/1428) |
| Midnight and noon | [Babel #834](https://github.com/python-babel/babel/pull/834) | [#1366](https://github.com/python-babel/babel/pull/1366) |
| Falsey key function | [More Itertools c345290](https://github.com/more-itertools/more-itertools/commit/c345290c) | [#1311](https://github.com/more-itertools/more-itertools/pull/1311) |
| Falsey bucket validator | [More Itertools #167](https://github.com/more-itertools/more-itertools/pull/167) | [#1308](https://github.com/more-itertools/more-itertools/pull/1308) |
| Large range equality | [More Itertools #1216](https://github.com/more-itertools/more-itertools/pull/1216) | [#1345](https://github.com/more-itertools/more-itertools/pull/1345) |
| Errors raised during iteration | [More Itertools 8dbf8ae](https://github.com/more-itertools/more-itertools/commit/8dbf8ae7) | [#1251](https://github.com/more-itertools/more-itertools/pull/1251) |

## Scoring

- **Target recall** counts completed defect patches with at least one correct diagnosis of the specified issue, divided by completed defect patches. A valid unrelated finding cannot satisfy the target.
- **Fix false-positive rate** counts control patches with at least one confirmed false alarm, divided by completed controls with a determinate outcome. Two incorrect comments on one fix count once. A correct unrelated finding does not become a false alarm just because a change was merged.
- **False discovery share** counts incorrect comments divided by all decided, distinct comments. Its complement is comment precision. Uncertain and duplicate findings stay outside this denominator. A dash means the rate is undefined.
- **Coverage** records incomplete reviews separately. They never count as clean. An unresolved control with no proven false alarm is excluded from the rate. Wilson intervals illustrate the uncertainty from small denominators. These convenience samples cannot establish an organization-wide rate.

The raw stage counts anchored candidates. The verified stage includes only those surviving verification and policy filters. Scoring concerns the diagnosis. A correct diagnosis can have a bad suggested fix. Each finding has an evidence note in its run ledger. These labels are an assistant assessment against upstream evidence, with no independent human sign-off. The original model is never asked to grade its own accuracy.

## What changed

The original logic reviewer saw a file prefix, and changes late in a file could have no surrounding context during verification. The revised reviewer centers context on changed lines, follows local Python method calls and shows the verifier both sides of the hunk. It requests structured JSON and asks the model to demonstrate the behavior on a supported input. The confidence floor remains 0.8.

- **Primary** uses the Groq-hosted 120B model. The first run covers all 16 development patches. The second run covers just the eight controls to preserve production quota. The original false alarm assumed a Babel lookup fallback. The revised run instead flagged the valid falsey-callable correction in More Itertools. Both runs therefore had one false alarm in eight controls.
- **Comparison** runs use Groq's 20B model, leaving the deployed default unchanged. Both completed 15 of 16 patches. The unavailable defect differs across runs. On their six shared completed defects the old reviewer caught one and the revised reviewer caught two. This is a development-set observation.
- **Holdout** uses the 20B model on 16 additional accepted changes. It tests false alarms only. A conservative Python check for an equivalent replacement was added after the primary rerun and before this sample. Replaying the displayed More Itertools suggestion triggered that check. The historical result is left intact.
- **Fallback pilot** runs on Qwen completed four of nine attempted patches before the context change and one of three afterward. Output validation failures and rate limiting prevented a comparable run. They are excluded from accuracy comparisons. No automatic model substitution occurs during benchmark runs.

## Follow-up checks

On the separate control sample, the 20B reviewer completed 14 cases at first. Two malformed model responses succeeded on one retry each. The verifier removed a claim about [month-end dates](https://github.com/arrow-py/arrow/pull/844). Two other incorrect diagnoses survived, giving **2/16** false alarms with a 95% Wilson interval of **3.5% to 36.0%**.

- [More Itertools #1253](https://github.com/more-itertools/more-itertools/pull/1253) intentionally changed empty iteration behavior. The compatibility observation is real. The claim that the new result violated the expected behavior contradicts the updated tests.
- [Arrow #1099](https://github.com/arrow-py/arrow/pull/1099) added a timezone prefix. The primary claim that the expression had an unclosed group was false. Its separate observation that matching allows a prefix was accurate. These labels score the main diagnosis, and both deserve a second opinion from a human reviewer.

After scoring, the verifier was changed to check matching test diffs available in the same PR. Its prompt now asks for evidence before the decision and avoids a prefilled positive verdict. In a targeted replay of the two saved diagnoses, the 20B model rejected the first but retained the second. It retained both known true diagnoses used as controls (file sizes and clock parsing). The replay used the observed titles, descriptions and locations with reconstructed candidate metadata. These four examples are development checks and do not revise the table. A new blind run is needed to quantify the final change.

The primary run missed issues in callback truthiness, iteration, context-specific lookups and large ranges. The [follow-up study](recall/README.md) used a larger set and held model decisions fixed. Independent human adjudication remains outstanding. Repeated votes from the owner should be tracked separately from this historical sample.

## Reproduce and audit

Install the production dependencies and Git. Scoring runs offline with no keys. Fetching source uses public Git over HTTPS into ignored bare repositories under `data/field/repos`. The default budget of zero validates inputs without inference.

```sh
python -m benchmarks.tools.score_history --check
python -m benchmarks.tools.replay_history --fetch
python -m benchmarks.tools.replay_history --holdout --fetch
```

For a fresh run, set `GROQ_API_KEY` locally. Budget counts logical calls including verification. Provider retries can generate extra HTTP requests. The program disables fallback and never posts to GitHub. The second command retries incomplete cases only. A changed model, reviewer, scope or dataset requires a new run name.

```sh
python -m benchmarks.tools.replay_history --name trial --budget 32
python -m benchmarks.tools.replay_history --name trial --resume --budget 6
python -m benchmarks.tools.replay_history --holdout --name unseen-trial --model openai/gpt-oss-20b --budget 32
```

Inspect the ignored local run JSON, the pinned code, and the test diff. Record one entry per anchored candidate, keyed by patch ID and zero-based finding ID. Use `target` for the named regression, `other` for an independently supported defect, `false` for a contradicted claim, `uncertain` for insufficient evidence, or `duplicate` for a repeated diagnosis. For example, the following annotation would apply to a candidate that specifically misreads the Babel lookup.

```json
{"catalog-fix/0": ["false", "The method normalizes a tuple key. It does not implement the alleged fallback."]}
```

```sh
python -m benchmarks.tools.score_history --run data/field/trial.json --labels data/field/labels.json --export benchmarks/runs/trial.json
python -m benchmarks.tools.score_history --write
```

The export keeps identifiers, claim titles, body fingerprints, evidence notes, timings and observed token counts. Full prose, raw sources and credentials remain local. Review the ledger before sharing it. The committed report can be reproduced exactly from these ledgers. Fresh model responses can vary.

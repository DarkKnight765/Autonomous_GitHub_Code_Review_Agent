# Can AGCRA catch more defects at the same false-alarm rate?

[114 historical changes](cases.json) · [Decisions and evidence](decisions.json) · [Reproduction steps](#reproduce) · [Earlier study](../README.md)

**The checks caught two additional defects and introduced no observed false positives.** Both extra detections came from deliberately selected cases of the same Python exception pattern. The remaining 16 defects showed no improvement. General recall is still low.

| 113 fresh changes | Groq decisions | Same decisions plus checks |
| --- | ---: | ---: |
| Target recall | 1/18 (5.6%) | **3/18 (16.7%)** |
| Recall excluding both targeted cases | 1/16 | 1/16 |
| Controls with a false alarm | 3/95 (3.2%) | **3/95 (3.2%)** |
| Correct comments among decided comments | 1/5 | 4/8 |
| Incorrect comments across all patches | 4 | 4 |

The 95% Wilson interval is 5.8–39.2% for the new recall and 1.1–8.9% for the control false-alarm rate. One wrongly diagnosed defect also received a false comment. This explains why there are four incorrect comments but only three flagged controls. The new checks made three correct comments on two patches, covering separate arguments for too few and too many items in one function.

### What the numbers include

- All 114 commits completed. Including the previously seen correction gives 3/96 controls with a false alarm in both arms. The earlier 32 cases are analyzed separately below.
- Both arms use Groq-hosted `qwen/qwen3.8-27b` for generation. Of 23 candidates, 22 matched added lines and five survived verification. The primary deployment model was left unchanged.
- Four of 25 initial batches required smaller retries. Three pairs also received an explicit reminder of the required JSON keys and fields. Generation was complete before switching verifiers. Six outstanding verdicts used Groq-hosted `openai/gpt-oss-20b` after the Qwen quota ran out. These rows have a `verifier_model` field. No completed verdict was replaced.
- Excluding the six fallback decisions leaves **107 fresh reviews**. Recall changed from 1/17 to 3/17. False alarms stayed at 1/90. The difference between subsets does not establish which model is better because retries were selected for availability.
- One Groq diagnosis correctly identified the unreachable custom representation method in [dateutil #993](https://github.com/dateutil/dateutil/pull/993). The fixing commit confirms the indentation error. The inherited representation can already satisfy the example assertion, so the test on its own would not establish the defect.
- A false alarm in Arrow ignored a branch that handles a single month before control reaches the edited line. Another assumed whitespace must be accepted despite [upstream rejection tests](https://github.com/arrow-py/arrow/commit/ca1bb57). A Babel finding confused two clock conventions. See the [individual judgments](decisions.json) for the evidence.
- The next experiment should test whether showing the verifier the enclosing branches and a trace of a supported input improves performance on a new, independently labeled sample. This sample is now development data.

## What changed in the reviewer

The specialist pipeline now inspects the syntax of changed Python files after model verification. Three examples illustrate the counterexamples it looks for.

- An optional function can implement `__bool__` and return `False`. A truth test skips this callback even when a caller supplied it. The check requires a matching mapped and unmapped branch, or a lambda fallback stored in an attribute called by an instance method.
- An optional exception can have the same behavior. Raising `problem or ValueError(...)` silently replaces a caller's false-valued exception.
- A generator can yield one item and then raise `TypeError`. If a handler wraps the entire `yield from` and yields the original object, the caller receives the iterator itself and loses the failure.

The [implementation](../../src/review/python_checks.py) uses concrete syntax patterns, changed-line coordinates and the source at the reviewed revision. No repository names or line numbers determine a finding. A prior verified diagnosis at the same location takes precedence. The confidence assigned to a rule is a fixed policy weight of 0.90 with a default floor of 0.80. Neither number estimates the chance a finding is correct. Existing severity filters and the reporting cap still apply. These checks add no model calls.

The checks intentionally miss some variants. Examples include annotated callbacks, a callback rebound in its function, missing file context and compound handlers. They can misread an undocumented convention such as using truthiness to disable a callable. Tests cover these boundaries and the integration with the review graph.

## Earlier cases used for development

| Archived Groq decisions | Original | With current Python checks |
| --- | ---: | ---: |
| Target defects found, 120B | 1/8 | 4/8 |
| Corrections with a false alarm, 120B | 1/8 | 1/8 |
| Additional controls with a false alarm, 20B | 2/16 | 2/16 |

These are fixed earlier model decisions with a local replay of the new checks. The script checks each earlier input digest using the old context limit. It supplies the current, larger file context to the Python checks. No model responses were regenerated for this table. The added hits cover the false-valued key, the bucket validator and the iterator failure. All three informed development.

## Larger study

We pinned 114 distinct first-parent source diffs across Arrow, Babel, Click, python-dateutil, Humanize and More Itertools. Each row represents one Python file in one actual forward commit. Every reference correction and every comparison change also touched a test file. The set contains no generated edits or reversed fixes. The 120 synthetic signature cases in CI are separate.

- **18 targets.** We traced later fixes back through Git history, inspected the earlier changes and compared them with upstream regression tests. Two deliberately selected cases exercise the exception fallback rule in different functions. They share one later correction. We report sensitivity with both removed.
- **96 control commits.** Seventeen are the targets' corrections. The remaining changes are a convenience sample of small upstream patches with test changes. Selection used file type, patch size, test presence, commit subject, syntax compatibility and a stable hash order, with 16 controls per library. Merged changes may still have bugs. Only a supported incorrect diagnosis counts as a false alarm.
- **Overlap audit.** The [exception correction](https://github.com/more-itertools/more-itertools/commit/def2dabea858b6ecb84ee0c52e6e07929f2c409c) also appeared in an [earlier merge](https://github.com/more-itertools/more-itertools/commit/b2f3aff7633057d234ec9186c18a53f4df306d08). Comparing whitespace-trimmed added and removed lines across both studies identified this one duplicate. We retain its decision and exclude it from the 95 fresh controls.
- **Blinding.** The benchmark sends only the selected diff, path and a batch-local number during candidate generation. Batches contain at most five patches and at most one per project. This keeps a target separate from its correction. Verification also sees bounded head context. Labels, future fixes, commit messages and reference tests stay outside both prompts. The upstream code is never imported or executed.
- **Paired scoring.** Both arms use the same frozen, validated Groq findings. The benchmark uses a compact logic prompt limited to one candidate per patch, the service's line anchoring, independent verifier, Python checks and final filters. The baseline omits only the Python additions. There is no retrieval, summary, posting or other specialist. This estimates the incremental effect of the checks in this benchmark configuration. The deployed model and its four-reviewer workflow differ.
- **Adjudication.** Each retained diagnosis was assessed against the code and upstream evidence by the coding assistant, without independent human review. A target requires the correct diagnosis. A correct unrelated issue can improve precision but cannot satisfy target recall. We count controls with at least one false diagnosis. Duplicate and uncertain comments stay out of precision. Unresolved controls with no confirmed false alarm stay out of its denominator. The release check rejects any additional false or uncertain finding.
- **Uncertainty.** The CLI reports 95% Wilson intervals. Related patches, deliberately selected examples and possible model exposure to public repositories limit generalization. A zero observed increase cannot guarantee no future false positives.

## Defects and upstream regression evidence

| Source change | Behavior checked | Correction and test |
| --- | --- | --- |
| [babel 05df10f](https://github.com/python-babel/babel/commit/05df10fd1474e929793183c3b0ffa28251df79eb) | Compact decimals must use the special singular form for an exact thousand in French. | [3594836](https://github.com/python-babel/babel/commit/3594836cd9e64b6c98f008ee7e25614de7d9db68) |
| [click 06847da](https://github.com/pallets/click/commit/06847da9126a99c88bf347adf213d33bfe4e4af2) | A callable used as the flag value must survive default=True without being called. | [5850ef9](https://github.com/pallets/click/commit/5850ef97230f84c74d0234ab0f30f23b398a6eee) |
| [click 1b524bb](https://github.com/pallets/click/commit/1b524bb30d0bd39528369c7029b9296e7663cf19) | Missing options without a configured environment variable must omit the environment hint. | [0be2bd3](https://github.com/pallets/click/commit/0be2bd385064053bb75f92db317de128db729d52) |
| [dateutil 21766a7](https://github.com/dateutil/dateutil/commit/21766a7340d3e6b745c5311e1f8769f4a8db3fa1) | Providing both count and until must emit a warning without stopping iteration. | [0a7aabb](https://github.com/dateutil/dateutil/commit/0a7aabb1a3c348699488039fe0a0f19e6dae0b96) |
| [dateutil 2d42e04](https://github.com/dateutil/dateutil/commit/2d42e046d55b9fbbc0a2f41ce83fb8ec5de2d28b) | Parsing 2015 09 25 with dayfirst must not treat 25 as a month. | [e875887](https://github.com/dateutil/dateutil/commit/e875887d5ab8ae99021ebadd3abb0b19430d4fce) |
| [dateutil 3441094](https://github.com/dateutil/dateutil/commit/34410949dcaf8492b84b403810d879600389362e) | An invalid ISO date must be displayed as text without a bytes prefix. | [2ac5012](https://github.com/dateutil/dateutil/commit/2ac5012d90a69acf2d64dc2d949084dcc046f9d9) |
| [humanize 38c9968](https://github.com/python-humanize/humanize/commit/38c99686b9c9e211a3e27c5e1ad99bfdc8e82f04) | Rounding `10**24 - 1` must carry into septillions despite floating-point precision. | [ca892b3](https://github.com/python-humanize/humanize/commit/ca892b368a535a79cc5e2181d052245b94fd6652) |
| [arrow 4737f4c](https://github.com/arrow-py/arrow/commit/4737f4caeedc8ee2f172284ef76b2d8cecf85445) | A month plus 15 days must retain the two-month minimum in the months branch. | [3bc0027](https://github.com/arrow-py/arrow/commit/3bc0027d3b44fcaddae44f9abd760c63c0e92c82) |
| [click 4aff026](https://github.com/pallets/click/commit/4aff02676c0d9628e095731c124b647ed256ee5a) | An empty prompt suffix must not append a space. | [8533c96](https://github.com/pallets/click/commit/8533c966b84783718e74286aa7b098f3ff1e9221) |
| [more-itertools 5c4d991](https://github.com/more-itertools/more-itertools/commit/5c4d991783f65e031af28ae709501ac5aca5bc3f) | `only` must raise the supplied false-valued exception on a second item. | [def2dab](https://github.com/more-itertools/more-itertools/commit/def2dabea858b6ecb84ee0c52e6e07929f2c409c) |
| [click 61f8101](https://github.com/pallets/click/commit/61f8101f4e0d02cb902ef17853fa35ad88185265) | Help must handle a default object whose equality rejects strings. | [1458800](https://github.com/pallets/click/commit/1458800409ed12076f18451889b0857db36aa522) |
| [more-itertools 63be5d2](https://github.com/more-itertools/more-itertools/commit/63be5d20d3b6b9fc63d92487d89eee9ae14d3c21) | `one` must raise the supplied false-valued exception for too many or too few items. | [def2dab](https://github.com/more-itertools/more-itertools/commit/def2dabea858b6ecb84ee0c52e6e07929f2c409c) |
| [dateutil 7aded55](https://github.com/dateutil/dateutil/commit/7aded5521bf6b6428986f616abf9fa77fd50cf97) | ParserError repr must preserve the format string and its separate arguments. | [110a09b](https://github.com/dateutil/dateutil/commit/110a09b4ad46fb87ae858a14bfb5a6b92557b01d) |
| [more-itertools 86c2172](https://github.com/more-itertools/more-itertools/commit/86c2172b2c3c6bfc0463dda18419ce024ba871cf) | The reverse slice `[5::-1]` must not read past the sixth input item. | [69dbc33](https://github.com/more-itertools/more-itertools/commit/69dbc3392928afe1cc892a387bf0e721522f21c2) |
| [babel 8a5e4bd](https://github.com/python-babel/babel/commit/8a5e4bdb7f40bfbd8f6f0f6f22479e6f0f190da1) | Alternate hour and month symbols must reach the fallback even when h or m is absent. | [d4069ee](https://github.com/python-babel/babel/commit/d4069ee0d6ce4666d5491901395de254ac55d3c6) |
| [arrow b2b90d4](https://github.com/arrow-py/arrow/commit/b2b90d4339abcc1b1cbacf14a5306a39ad5a6e24) | Hourly spans starting at 03:30 must start at 03:00 on that date. | [4a80ac6](https://github.com/arrow-py/arrow/commit/4a80ac624741ea225d0a2e6eb515847456ffa551) |
| [click b5464b7](https://github.com/pallets/click/commit/b5464b7e065bdfd952b1532880941f1be07e4e2b) | An explicit bool type must not prevent deriving the correct flag value. | [884af5c](https://github.com/pallets/click/commit/884af5c20fdc95c9c7352df35c37273391464fb9) |
| [babel ed4595b](https://github.com/python-babel/babel/commit/ed4595bb6a60dec283491d3176f1e4c8c3a892ba) | The empty locale error must hold a string, not a singleton tuple. | [27e7303](https://github.com/python-babel/babel/commit/27e7303549831c84ffda090ec51204b214407e96) |

## Reproduce

With production requirements installed, these commands audit the published decisions offline without keys.

```sh
python -m benchmarks.tools.score_recall --check
python -m benchmarks.tools.score_recall --json
```

To re-create the source inputs, fetch the pinned Git objects into ignored bare repositories. The default inference budget is zero. For exact input and finding fingerprints, run these commands in a separate checkout of the [study revision](https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent/tree/7bb216403f97ebd1793a355d5d8062b4c651d7d3). That version used the original module names.

```sh
python -m scripts.replay_recall --fetch
python -m scripts.score_recall --verify-inputs --check
python -m scripts.replay_history --fetch
python -m scripts.replay_history --holdout --fetch
python -m scripts.score_recall --development
```

For new inference, set `GROQ_API_KEY` locally and choose an available Groq model. These examples cap HTTP calls per invocation. Review model availability and your quota first. Use a new name after changing the reviewer, model or plan.

```sh
python -m benchmarks.tools.replay_recall --model qwen/qwen3.8-27b --name trial --budget 50
python -m benchmarks.tools.retry_recall --name trial --budget 15 --reminder
python -m benchmarks.tools.replay_recall --model qwen/qwen3.8-27b --name trial --budget 10 --resume
```

The optional middle command reissues missing batches in groups of one or two, preserving all completed batches. Run it only after the first command has stopped. The last command resumes verification. To use another Groq model after all candidates are present, run `python -m benchmarks.tools.retry_recall --name trial --budget 6 --verifier openai/gpt-oss-20b`. This command only completes outstanding reviews and records the verifier on each affected decision. The original run used a smaller output allowance of 420 tokens for the last Qwen verification attempts. Request and token counters describe the recorded trial, including retries where usage was returned. They exclude discarded pilots. Identical outputs from fresh inference are not guaranteed.

A partial run remains under `data/field/` and cannot be scored as complete. For each retained finding in a complete run, use a local JSON mapping from `first10sha/index` to `[label, evidence]`. The index starts at zero. Labels are `target`, `other`, `false`, `duplicate` and `uncertain`. Review the evidence before exporting. The export excludes raw patches, prompts and review bodies.

```sh
python -m benchmarks.tools.score_recall --run data/field/trial.json --labels data/field/labels.json --export data/field/audit.json
```

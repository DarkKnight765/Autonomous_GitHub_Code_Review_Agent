# Historical review results

Generated offline with python -m benchmarks.tools.score_history --write. See [method and limitations](README.md).

| Run | Stage | Completed | Target recall | Fix false-positive rate | False share of decided comments | Uncertain comments |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [comparison-original](runs/comparison-original.json) | raw | 15/16 | 2/7 (28.6%) | 0/8 (0.0%) | 0/2 (0.0%) | 0 |
| [comparison-original](runs/comparison-original.json) | verified | 15/16 | 1/7 (14.3%) | 0/8 (0.0%) | 0/1 (0.0%) | 0 |
| [comparison-revised](runs/comparison-revised.json) | raw | 15/16 | 2/7 (28.6%) | 0/8 (0.0%) | 1/5 (20.0%) | 1 |
| [comparison-revised](runs/comparison-revised.json) | verified | 15/16 | 2/7 (28.6%) | 0/8 (0.0%) | 0/4 (0.0%) | 0 |
| [holdout](runs/holdout.json) | raw | 16/16 | — | 3/16 (18.8%) | 3/3 (100.0%) | 0 |
| [holdout](runs/holdout.json) | verified | 16/16 | — | 2/16 (12.5%) | 2/2 (100.0%) | 0 |
| [primary-original](runs/primary-original.json) | raw | 16/16 | 3/8 (37.5%) | 1/8 (12.5%) | 2/7 (28.6%) | 2 |
| [primary-original](runs/primary-original.json) | verified | 16/16 | 1/8 (12.5%) | 1/8 (12.5%) | 1/3 (33.3%) | 2 |
| [primary-revised-fixes](runs/primary-revised-fixes.json) | raw | 8/8 | — | 1/8 (12.5%) | 1/1 (100.0%) | 0 |
| [primary-revised-fixes](runs/primary-revised-fixes.json) | verified | 8/8 | — | 1/8 (12.5%) | 1/1 (100.0%) | 0 |

## comparison-original

Groq openai/gpt-oss-20b · logic · 2026-12-28 UTC

Target defects caught after verification — clock-defect

Fixes with a confirmed false alarm — none measured

95% Wilson interval for the observed fix false-positive rate — 0.0% to 32.4%.

Failed — precision-defect

## comparison-revised

Groq openai/gpt-oss-20b · logic · 2026-12-28 UTC

Target defects caught after verification — filesize-defect, clock-defect

Fixes with a confirmed false alarm — none measured

95% Wilson interval for the observed fix false-positive rate — 0.0% to 32.4%.

Failed — catalog-defect

## holdout

Groq openai/gpt-oss-20b · logic · 2026-12-28 UTC

Target defects caught after verification — none measured

Fixes with a confirmed false alarm — empty-split-fix, utc-prefix-fix

95% Wilson interval for the observed fix false-positive rate — 3.5% to 36.0%.

## primary-original

Groq openai/gpt-oss-120b · logic · 2026-12-28 UTC

Target defects caught after verification — clock-defect

Fixes with a confirmed false alarm — catalog-fix

95% Wilson interval for the observed fix false-positive rate — 2.2% to 47.1%.

## primary-revised-fixes

Groq openai/gpt-oss-120b · logic · 2026-12-28 UTC

Target defects caught after verification — none measured

Fixes with a confirmed false alarm — unique-fix

95% Wilson interval for the observed fix false-positive rate — 2.2% to 47.1%.

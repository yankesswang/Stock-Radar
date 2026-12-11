# Quant research and descriptive factor integration

The research protocol is frozen in
[`experiments/quant_suite/protocol.json`](../experiments/quant_suite/protocol.json).
It covers all current non-ETF `STOCK_LIST` symbols, 5/20/60-session holding
periods, top 5/10/20 baskets, 5/10/25/50 bps each side, seven factor baselines,
raw-return and cross-sectional-rank LightGBM (three seeds), a rank-feature ridge
model, validation-selected models, and half-model/half-momentum ensembles.
The original 50-stock pilot and all other usable tracked stocks are identified
separately. Expanding-window tests start in 2020. The last six months before
each test year form validation; training and validation outcomes crossing the
next segment's boundary are purged.

## Reproduce and resume

```bash
uv run --script experiments/quant_suite/prepare.py --output data/research/quant-suite-v1
OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2 uv run --script experiments/quant_suite/run.py --data data/research/quant-suite-v1
uv run --script experiments/quant_suite/verify.py --data data/research/quant-suite-v1
OPENBLAS_NUM_THREADS=2 uv run --script experiments/quant_suite/audit_models.py --data data/research/quant-suite-v1
uv run --script experiments/quant_suite/report.py --data data/research/quant-suite-v1
uv run --no-project --python 3.12 --with pyqlib==0.9.7 --with pytest==9.0.2 python -m pytest experiments/quant_suite/test_suite.py
```

The scripts run in a separate Python 3.12 environment. They do not install Qlib
into the application environment. Downloads retain raw Yahoo responses and
adjust OHLC using `adjclose/close`; no VWAP is invented. Qlib supplies its own
Alpha158 expressions with VWAP excluded (157 features). Invalid dates, missing
prices, too-short histories and unavailable tickers appear in the data manifest.
Current Yahoo histories are retrospectively adjusted and not point-in-time data.

Feature eligibility depends only on information available at the signal close:
253 continuous observations, at least $5m average daily dollar volume and at
least 150 available Qlib features. Eligibility is never filtered by future
return availability. If a selected stock has a missing entry, exit or mark
price, the experiment cell is explicitly invalidated, not silently reselected.

Model results resume by completed year/horizon. Source and input signatures
must match; changes require a new run directory. A training process that is
still alive must be polled, not restarted based on a delayed log message.

## Evaluation and deployment gate

Entry occurs at next-session open and exit after the specified number of
sessions. Baskets are equal weighted at entry and drift during the holding
period. Rebalances do not overlap. All active sleeves fully liquidate and
re-enter, including retained names; SPY buy-and-hold pays only entry and final
exit costs. Daily close wealth between rebalances supplies daily drawdown.
This conservative cost convention is not an estimate of optimized turnover.
Annual returns are grouped by entry year; cross-year holdings stay with that
entry cohort. Only complete holding periods are evaluated, so different
horizons may have different final exit dates. The report lists those endpoints.

Every cell is reported. Paired moving-block bootstrap resamples are shared
across methods, with a maximum standardized error statistic within each cell
and Bonferroni correction across the grid. These intervals are estimates, not
proof against survivorship bias, correlated market regimes or data revisions.

Ranking promotion requires a positive adjusted lower confidence bound,
year-by-year consistency, tolerable drawdown, robustness at 25 bps, replication
outside the original pilot and a point-in-time universe. The current curated
universe fails the last requirement. Profitability alone cannot approve it.
Historical forecasts, valuations and Mimi zones are unavailable, so the suite
does not claim a historical replay of the complete live scanner.

## Completed experiment results — 2026-12-06

The offline matrix completed all 1,800 result rows on 552 usable current tracked
equities. No alternative had a positive familywise-adjusted lower confidence
bound versus 63-session momentum. All 147 saved models were reloaded and
221,109 sampled prediction values reproduced. No ranking change was approved.

The local RD-Agent factor trials failed after their bounded repair rounds;
one also contained negative shifts without instrument grouping. Model proposal
trials exposed repeated/truncated JSON and the local server's explicit
`prediction aborted, token repeat limit reached` error. Concise prompts and
bounded anti-repetition sampling allowed a two-layer 64-unit MLP to execute.
Its language-model critic rejected it despite successful execution and correct
output shape. The exact generated source was then independently frozen,
trained and evaluated; this is not an end-to-end RD-Agent workflow success.

Independent holdout results cover 2024-01-02 through 2026-11-25 (729 sessions):

| Model | Cost each side | Net CAGR | Daily maximum drawdown |
|---|---:|---:|---:|
| ALPHA20 / LightGBM control | 10 bps | 17.94% | -19.64% |
| Generated MLP | 10 bps | 8.44% | -24.45% |
| ALPHA20 / LightGBM control | 25 bps | 2.06% | -21.34% |
| Generated MLP | 25 bps | -6.58% | -30.35% |

The MLP looked better during 2022–2023 but underperformed the control in the
untouched later period and deteriorated with higher costs. Both saved models
passed prediction round trips. Removing all later provider data at three
cutoffs reproduced 137,900 earlier predictions across six prefix checks.
These daily TopkDropout portfolios differ from the offline matrix's
nonoverlapping holding-period baskets; their CAGRs are not directly comparable.
The independent comparison uses one seed and one generated candidate, with the
same current-universe/Yahoo adjustment limitations. It establishes no reliable
incremental alpha. Neither the generated factor nor model was promoted.

Evidence is retained in `data/research/rdagent-runtime/execution_audit.json` and
`independent-mlp-v1-attempt1/` (frozen source, settings, predictions, daily
wealth components, saved models and terminal status). The combined HTML report
is `data/research/quant-suite-v1/report.html`.

## Application integration

`src/analysis/quant_factors.py` is the shared pandas-only factor implementation.
The portfolio technical collector requests consistently adjusted Yahoo OHLCV,
with its existing adjusted yfinance fallback. The chart endpoint's default raw
price behavior is preserved. Quant context uses completed New York sessions
(today's bar becomes eligible 15 minutes after the regular close), rejects
unverified adjustments and suppresses data more than seven calendar days old.

The scanner attaches `quant_context`; Stage-2 briefings show 63-session momentum,
annualized realized volatility and the observation date. Python copies these
fields into the journal and tracker, overriding any LLM-provided factor values.
War Room cards display this descriptive context. It is neither a probability
nor a trading action; it does not change the existing signal score or ordering.
`GET /api/opportunities/quant-context/AAPL` exposes the same completed-session
context for one ticker without running the full universe scan or an LLM.

## RD-Agent environment

Official RD-Agent documentation currently supports Linux and uses Docker for
the Qlib factor workflow:

- <https://github.com/microsoft/RD-Agent#-quick-start>
- <https://github.com/microsoft/RD-Agent/blob/main/rdagent/scenarios/qlib/experiment/utils.py>

The initial macOS audit found no Docker or chat/embedding backend. Its official
`rdagent health_check --no-check-env` invocation logged a refused Docker
connection despite returning exit code zero. That historical failure is retained
under `rdagent_environment.json`; it is not evidence of a successful experiment.

The execution environment is now available. A dedicated `stock-radar-rd` Colima
profile runs Linux ARM with two CPUs and 2 GiB memory. RD-Agent 1.0.0 and the
official Qlib v0.9.7 source are installed in an independent CPU image. The image
uses the release source because PyPI has no Linux ARM wheel for that Qlib
version. The existing application Python environment is independent.

[`experiments/rdagent_local/README.md`](../experiments/rdagent_local/README.md)
documents the executable adapter and bounded protocol. Chat and embeddings use
local Ollama (`qwen2.5-coder:3b` and `nomic-embed-text`) through a loopback-only
tunnel. No API credentials or CLI agents are involved. Generated code runs
inside the Linux container with read-only public input and an output directory;
home, portfolio data and Docker sockets are not mounted.

The container preflight passed real chat, two distinct 768-dimensional embeddings
and Qlib expression execution. The official ALPHA20/LightGBM baseline also
completed training, prediction, trading backtest and metric extraction through
RD-Agent's actual Qlib runner. This control is not an agent-generated candidate.

Agent input is restricted to 2015–2023 for the original 50-stock pilot universe.
Training ends in 2020, validation is 2021 and research feedback is 2022–2023.
The agent cannot access 2024–2026 histories. Templates use US market rules,
SPY, next-session open execution and 10 bps each side. No VWAP is fabricated.
Current surviving-stock selection remains a limitation for this experiment too.

Per-case terminal statuses, exact model exchanges, HTTP error bodies, package
versions, source hashes and generated programs are retained under
`data/research/rdagent-runtime/`. Failed proposals and failed code repair rounds
must be reported as failures, with no held-out performance estimate. A small
local model's failure does not establish how RD-Agent would perform with a
stronger model. `audit_outputs.py` independently summarizes evidence and flags
obvious future-looking operations; absence of a static warning does not prove
causality. A viable generated candidate still needs prefix replay and separate
held-out evaluation before usefulness can be assessed.

Generated inputs, models and results remain under ignored `data/research/`.
Do not commit market caches, private portfolio data, credentials or generated
reports. The research protocol, source and tests are versionable.

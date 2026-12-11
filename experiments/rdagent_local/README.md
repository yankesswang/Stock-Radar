# Local RD-Agent experiment

This runs the real RD-Agent 1.0.0 factor and model loops in a Linux ARM CPU
container. The adapter changes environment provisioning and the CN/GPU default
templates; upstream proposal, coding, execution and feedback remain in use.
The protocol is in `protocol.json`. This is a bounded local-model experiment,
not a reproduction of upstream results obtained with stronger hosted models.

## Prerequisites

Use the dedicated `stock-radar-rd` Colima profile and Docker context
`colima-stock-radar-rd`. It needs two CPUs, 2 GiB memory, and a disk large enough
for the Python/Torch/RD-Agent image. Mount only this project's
`data/research/rdagent-runtime` into that VM. Do not mount home, application
credentials, or the host Docker socket into experiment containers.

Run Ollama on host loopback port 11434 with `qwen2.5-coder:3b` and
`nomic-embed-text`. Forward VM loopback 11434 to the host with an SSH reverse
tunnel; the model API need not listen on the LAN. The backend explicitly rejects
non-loopback endpoints and has no cloud fallback. A local model also needs host
RAM in addition to the Linux VM allocation.

## Execute

From the stock-radar project root:

```bash
uv run --script experiments/rdagent_local/prepare.py
docker --context colima-stock-radar-rd build -t stock-radar-rd-cpu:3 experiments/rdagent_local
python3 experiments/rdagent_local/run_experiments.py --modes preflight --attempt 1
python3 experiments/rdagent_local/run_experiments.py --modes baseline --attempt 1
python3 experiments/rdagent_local/run_experiments.py --modes factor model --attempt 1
uv run --no-project --python 3.12 --with rdagent==1.0.0 --with pytest==9.0.2 python -m pytest experiments/rdagent_local/test_adapter.py
python3 experiments/rdagent_local/audit_outputs.py --attempt 3 --model-attempt 5
```

Build Qlib from the pinned official v0.9.7 source because that release has no
Linux ARM wheel on PyPI. The application environment remains independent.
The runner checks image/source hashes before execution and refuses to overwrite
an existing case directory. Use a new numeric attempt for a repaired retry.

Each case retains package versions, protocol, source hashes, model exchanges,
console output, generated code, framework workspaces and terminal status under
`data/research/rdagent-runtime/results/`. `preflight_passed` proves chat,
embeddings and real Qlib expression execution only. An evolution case is
`completed` only when a nonempty evaluated candidate and generated source exist.
A failure or missing candidate must not be counted as successful factor mining.
The `baseline` control runs the official ALPHA20/LightGBM workspace through
RD-Agent's real Qlib runner; it is never counted as an agent-generated candidate.
`audit_outputs.py` summarizes terminal evidence and flags obvious future-looking
Python operations. Its static checks can reject suspicious code but cannot prove
causality. Check the saved protocol revision and per-case package/source/model
records before comparing attempts with different output or sampling settings.

The agent sees public 2015–2023 histories only. Data from 2024 onward is reserved
for independent evaluation. Neither agent feedback nor a positive retrospective
return grants production ranking approval. Existing point-in-time-universe and
statistical promotion requirements still apply.

## Independent evaluation of the generated MLP

The final local trial produced an executable two-layer MLP with the correct
output shape; its language-model critic still rejected it. The independent
evaluator freezes that exact source without edits and runs without network
access. It trains on 2015–2020, uses 2021 for early stopping, and reports both
2022–2023 and the previously unavailable 2024 onward period at 10/25 bps each
side. It also reloads saved models and physically truncates provider files at
three dates to check that earlier predictions survive removal of later data.

```bash
uv run --script experiments/rdagent_local/prepare.py --output data/research/rdagent-runtime/evaluation-input --include-holdout-for-evaluation
python3 experiments/rdagent_local/evaluate_candidate.py
```

Later data cannot be prepared in the agent input directory by this command.
The independent evaluator uses the frozen attempt-5 candidate path and refuses
to overwrite its output. Use a new `--attempt` number for infrastructure retries.
This independent completion is not recorded as an end-to-end RD-Agent success.

Stop the task-owned tunnel, Ollama server and dedicated Colima profile after
the experiments to release memory. Preserve outputs and do not prune other
Docker contexts or user containers.

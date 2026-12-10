# llm-serving-on-k8s: requirements

This document states what the testbed must do and how far it has got.

## Purpose

To answer five questions about running an LLM on Kubernetes with measurements that can be traced
to committed data. The questions are listed in the [README](../README.md#the-five-questions).

## Users

- A DevOps engineer meeting GPU scheduling and LLM serving for the first time.
- A reader who wants to check how each figure was produced.

## Functional requirements

| ID | The testbed must | Status |
|---|---|---|
| F1 | reproduce GPU scheduling behaviour on a laptop with kind (`SCHED-01`, `SCHED-02`) | manifests written; experiment targets not implemented |
| F2 | run concurrency sweeps against a CPU engine on kind (`CPU-02`, `CPU-03`) | implemented, results committed |
| F3 | drive load, scrape metrics and compute percentiles with one code path | implemented (`bench/`, `scripts/analyse.py`) |
| F4 | replay a recorded run without the engine | implemented (`bench/replay_server.py`) |
| F5 | insert figures into `README.md` and `FINDINGS.md` from `data/` | implemented (`scripts/make_numbers.py`) |
| F6 | provision one GPU instance and install k3s with the NVIDIA device plugin | not written (`infra/`) |
| F7 | measure cold start, KV-cache saturation and batching on a GPU | not implemented |
| F8 | report five findings | not written |

## Non-functional requirements

| ID | Requirement | How it is checked |
|---|---|---|
| N1 | Generated figures are not edited by hand | `numbers.yml`, `tests/test_make_numbers.py` |
| N2 | Each `summary.json` follows from its raw file | `tests/test_analyse.py` |
| N3 | Every results file records the conditions that produced it | `tests/test_provenance.py` |
| N4 | `make check` needs nothing beyond Python | tests use the standard library |
| N5 | Cluster commands name their context | `Makefile`, `bench/cpu_lane.py` |

## Environment

Python 3 for the checks. The CPU lane also needs Docker, kind, `kubectl` and an image built from
[paged-attention-engine](https://github.com/Developer1010x/paged-attention-engine).

## Out of scope

Multi-node scheduling, MIG, vGPU, tensor or pipeline parallelism and large models. See
[`LIMITATIONS.md`](../LIMITATIONS.md).

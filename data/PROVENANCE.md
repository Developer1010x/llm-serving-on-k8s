# Provenance

Every results file under `data/` carries a header recording the exact conditions that produced it,
either as a leading `{"record_type": "provenance", ...}` line in a `.jsonl`, or as a
`<file>.provenance.json` sidecar. `tests/test_provenance.py` fails the build if any field is
missing or empty.

## Required fields

| Field | Meaning | Example value for a laptop run |
|---|---|---|
| `timestamp_utc` | ISO-8601, UTC | `2026-11-02T14:03:11Z` |
| `git_sha` | commit of this repo that produced the file | `a1b2c3d` |
| `command` | exact command line, so it can be re-run | `make exp-sched-01` |
| `instance_type` | what it ran on | `laptop-kind` |
| `gpu_model` | GPU, or `none` | `none` |
| `driver_version` | NVIDIA driver, or `none` | `none` |
| `cuda_version` | CUDA, or `none` | `none` |
| `vllm_version` | vLLM, or `none` | `none` |
| `k8s_version` | kind or k3s version, pinned | `v1.31.0` |
| `model_name` | served model, or `none` | `none` |
| `model_revision` | commit hash of the model — a tag is not enough, models get re-uploaded | `none` |

## Billed rate

_Not yet recorded. The cost figure is computed from the actual billed hourly rate taken from the
AWS invoice, recorded here, and never quoted from a pricing page._

| Instance type | Region | Billed USD/hr | Source | Date |
|---|---|---|---|---|
| _tbd_ | | | | |

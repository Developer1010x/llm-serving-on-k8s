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

## CPU-lane runs (`data/cpu-02/`, `data/cpu-03/`)

Written by `bench/cpu_lane.py` (see `docs/guide-cpu-lane.md`). The required fields are filled in
honestly for a run with no GPU and no vLLM, rather than left blank:

| Field | CPU-lane value |
|---|---|
| `git_sha` | `git describe --always --dirty` of this repo — `-dirty` means the harness had uncommitted changes when it ran |
| `instance_type` | `laptop-kind: <CPU> (<hardware model>), macOS <version>; Docker VM <CPUs> / <GiB>` |
| `gpu_model` | `none (CPU lane)` |
| `driver_version`, `cuda_version` | `none` |
| `vllm_version` | `n/a — paged-attention-engine <commit>`: the engine commit the image was built from |
| `k8s_version` | server version reported by the API server, plus the kind version |
| `model_name`, `model_revision` | the Deployment's `MODEL`, and the Hugging Face snapshot hash baked into the image (read from the pod) |

Extra fields record what a CPU number depends on: engine image ID, `NUM_KV_BLOCKS`, `BLOCK_SIZE`,
`MAX_NUM_SEQS`, CPU limit, `OMP_NUM_THREADS`, the load shape, the client path (`kubectl
port-forward`), the host's Low Power Mode setting and load average at the start, and a note that the
host is a shared laptop. `summary.json` carries a `summary.json.provenance.json` sidecar: the raw
file's header with `command` set to the `scripts/analyse.py` invocation that produced it.

## Billed rate

_Not yet recorded. The cost figure is computed from the actual billed hourly rate taken from the
AWS invoice, recorded here, and never quoted from a pricing page._

| Instance type | Region | Billed USD/hr | Source | Date |
|---|---|---|---|---|
| _tbd_ | | | | |

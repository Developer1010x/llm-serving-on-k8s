# The CPU lane — a walkthrough

The CPU lane was implemented in December 2026. This guide explains every file it added or changed,
why each one is shaped the way it is, how to run it, how to read what it produces and what goes
wrong. Read it with the code open; every claim about behaviour below points at the file that
implements it.

## 1. What problem it solves

The GPU half of this repository (GPU-01 to GPU-03) needs rented hardware, and rented minutes cannot
be spent debugging shell. The Makefile therefore gates `gpu-up` on `dry-run`: the harness has to run
end to end on a laptop first. Before this lane existed there was nothing for it to run against, so
`dry-run` was a stub that always failed.

The lane fills that gap with a real inference server: the
[paged-attention-engine](https://github.com/Developer1010x/paged-attention-engine), a small engine
implementing PagedAttention and continuous batching on GPT-2 small, with an OpenAI-style streaming
API and Prometheus metrics whose names mirror vLLM's (`paged_engine:` instead of `vllm:`). Because
the API and the metric shapes match, the same driver, scraper and analysis code can later point at
vLLM unchanged.

It also asks two of the five questions honestly on CPU:

| CPU experiment | GPU question it mirrors | What it measures |
|---|---|---|
| `CPU-02` | GPU-02: when the KV cache saturates, which metric sees it — and which ones lie? | A concurrency sweep with the KV pool shrunk so it fills at small concurrency; per level: KV usage, queue depth, preemptions, CPU utilisation, latency. |
| `CPU-03` | GPU-03: where does continuous batching stop buying throughput and start buying latency? | A concurrency sweep with a large KV pool; per level: tokens/s, TTFT, inter-token latency, end-to-end latency; the knee. |

What it cannot do is stand in for GPU numbers. See "What the CPU lane does not show" in
[`LIMITATIONS.md`](../LIMITATIONS.md).

## 2. The pieces

```
 host (macOS)                                      kind node (Docker VM)
 ------------                                      ---------------------
 make exp-cpu-0N
   bench/cpu_lane.py --- kubectl set env ------->  deployment/paged-engine (k8s/engine-cpu.yaml)
     |                --- kubectl port-forward -->   svc/paged-engine :8000
     |                --- kubectl exec cat cpu.stat (cgroup CPU counters, per level)
     +-- bench/driver.py ---- POST /v1/completions (SSE) ---> engine
           +-- bench/metrics_scrape.py --- GET /metrics (every second) ---> engine
     writes data/cpu-0N/raw.jsonl  (provenance line first)
   scripts/analyse.py   raw.jsonl -> summary.json (+ provenance sidecar)
   scripts/make_numbers.py   summary.json -> <!--num:...--> spans in README.md
```

| File | Status | Role |
|---|---|---|
| `k8s/engine-cpu.yaml` | new | Deployment + Service for the engine |
| `bench/cpu_lane.py` | new | Kubernetes glue: rollout, port-forward, CPU probe, provenance |
| `bench/driver.py` | was a stub | closed-loop streaming load generator; records raw timings only |
| `bench/metrics_scrape.py` | was a stub | Prometheus text parser, pinned metric names, background sampler |
| `bench/replay_server.py` | was a stub | serves a recorded run back with its recorded timings |
| `bench/otel_genai.py` | stub, reworded | still not implemented; not needed by either experiment |
| `scripts/analyse.py` | was a stub | percentiles, correlation, knee, constant-output assertion |
| `scripts/make_numbers.py` | was a stub | rewrites `<!--num:...-->` placeholders from `summary.json` |
| `tests/test_analyse.py`, `tests/test_bench.py`, `tests/test_make_numbers.py` | new | see section 7 |
| `Makefile` | changed | `cpu-lane-up`, `cpu-lane-down`, `exp-cpu-02`, `exp-cpu-03`, real `dry-run` |

## 3. The Kubernetes manifest, line by line

`k8s/engine-cpu.yaml` is deliberately small; each setting answers a question an interviewer asks.

- **`imagePullPolicy: Never`** — kind has no registry. `make cpu-lane-up` copies the locally built
  image into the node with `kind load docker-image`. If the image is missing from the node the pod
  shows `ErrImageNeverPull` instead of trying (and failing) to pull from Docker Hub.
- **`readinessProbe: /readyz`, `livenessProbe: /healthz`** — two different questions. Liveness asks
  "is the process wedged?" and the engine answers 200 as soon as HTTP is up, even while weights load,
  so a slow load is never killed and restarted in a loop. Readiness asks "should traffic come
  here?" and the engine answers 503 while loading and while draining, so the pod leaves the
  Service's endpoints before it stops serving. Pointing liveness at `/readyz` is the classic mistake:
  a long load or a drain would look like death.
- **`terminationGracePeriodSeconds: 45` > `DRAIN_TIMEOUT_S: 30`** — on SIGTERM the engine stops
  admitting and gives in-flight requests up to `DRAIN_TIMEOUT_S` to finish. The kubelet sends SIGKILL
  when the grace period runs out; if that came first, requests would be cut off mid-stream.
- **`requests == limits` (3 CPU, 3 GiB)** — makes the pod Guaranteed QoS, so it is the last thing
  evicted under memory pressure and its CPU share does not depend on neighbours. Sizing: the Docker
  VM has 4 CPUs and about 6 GB; the kind control plane requests 750m CPU (read from `kubectl describe
  node`), so 3 CPUs is what is left. Memory: GPT-2 small weights in fp32 are about 0.5 GB, the
  default 512 KV blocks are about 0.6 GB (blocks x 16 tokens x 72 KiB, per the engine README), plus
  PyTorch itself.
- **`OMP_NUM_THREADS: "3"`** — PyTorch sizes its thread pool from the CPUs it can see, which is the
  whole VM, not the cgroup quota. Four threads sharing a three-CPU quota get throttled. Verified in
  the pod: `torch.get_num_threads()` printed 3.
- **`strategy: Recreate`** — `exp-cpu-02` changes `NUM_KV_BLOCKS` with `kubectl set env`, which
  triggers a rollout. A rolling update would briefly run two engines, which do not fit.
- **`runAsNonRoot`, uid 10001, `drop: [ALL]`, no privilege escalation** — the image already runs as
  uid 10001; the manifest makes Kubernetes refuse to start it if that ever changes.

## 4. The harness

### `bench/driver.py` — load, recorded raw

Closed loop: at concurrency C, C worker threads each send a streaming request, wait for the final
`data: [DONE]`, and send the next, until the level's quota (`max(--requests-per-level, 2*C)`, so
every worker sends at least two) is used. Before the first level one untimed warm-up request absorbs
one-off start-up costs.

For each request it records `token_times_s` — the time from sending the request to the arrival of
each SSE chunk (the engine sends one chunk per token) — plus `e2e_s`, `completion_tokens`,
`finish_reason` and any error. TTFT is `token_times_s[0]`; inter-token latency is the difference of
consecutive entries. The driver computes **no** statistics: percentiles live only in
`scripts/analyse.py`, so there is exactly one implementation to test.

Every request is identical: a fixed, seeded list of prompt token ids (token ids rather than text, so
the length is exact) and `temperature: 0`. The engine has no prefix caching across requests, so
identical prompts do not get cheaper. Identical requests matter because `tokens/s` can be inflated by
simply generating fewer tokens; the analysis refuses to run if the number of generated tokens varies.

At every level boundary it takes a synchronous `/metrics` snapshot (for exact counter deltas, e.g.
preemptions per level) and calls the optional CPU probe.

### `bench/metrics_scrape.py` — pinned names

A small Prometheus text-format parser plus a background `Sampler` thread that scrapes once a second.
It keeps only the `PINNED` gauges and counters, with names taken verbatim from the engine's live
`/metrics` output, and records the source next to them as `docs/runbook.md` requires. The vLLM row is
marked unconfirmed until it is read from a real vLLM. A series that is absent stays absent — it is
never reported as zero, because a missing series and an idle one look identical once a zero is
written down. A failed scrape is recorded as an error sample, never dropped.

### `bench/cpu_lane.py` — the Kubernetes glue

Keeps the driver cluster-agnostic. It:

1. sets `NUM_KV_BLOCKS` on the Deployment (rollout only if it changed) and waits for the rollout;
2. runs `kubectl port-forward svc/paged-engine 18080:8000` and polls `/readyz` until it gets a 200;
3. builds the provenance header (section 6);
4. runs the sweep, passing a CPU probe that reads the container's cgroup v2 `cpu.stat`
   (`usage_usec`, `throttled_usec`) through `kubectl exec` at each level boundary;
5. stops the port-forward, even on failure.

Every kubectl call carries `--context kind-llm-serving-lab`, so it cannot hit another cluster.

**Why cgroup counters for CPU utilisation?** kind ships without metrics-server, so `kubectl top`
does not work, and the counters are what metrics-server would read anyway. Utilisation for a level
is `delta(usage_usec) / wall time / CPU limit`, so 1.0 means the pod used its whole three-CPU quota.

### `bench/replay_server.py` — re-running the analysis without hardware

Serves a recorded `raw.jsonl` back over the same API: the Nth request received gets the Nth recorded
request's token timings (wrapping round), streamed at the recorded offsets; `/metrics` returns the
recorded sample for the elapsed time. It preserves timings and the metric series. It does **not**
model load: the replay answers with recorded latencies whatever concurrency it is driven at. It can
re-run and check the analysis path (in CI, or after the GPU has been handed back); it can never
replace a measurement.

### `scripts/analyse.py` — the only place statistics happen

- **Percentiles**: linear interpolation between closest ranks (numpy's default), stated in the file
  because "p99" means different numbers under different definitions. With a few dozen requests per
  level, p99 is effectively the maximum — read it as such.
- **Per level**: tokens/s (all generated tokens / level wall time), TTFT p50/p90/p95/p99, ITL
  p50/p90/p99, e2e p50/p95/p99, mean running batch, mean and max queue depth, mean and max KV usage,
  preemptions (counter delta), CPU utilisation and throttled seconds.
- **Knee**: the first concurrency c whose next sweep step buys less than 10% more throughput
  (`T(next)/T(c) < 1.10`). With a doubling sweep: "doubling concurrency beyond c bought less than 10%
  more tokens/s". It also reports what that step cost in latency (`knee_e2e_p50_ratio`,
  `knee_ttft_p95_ratio`). The threshold is a parameter (`--knee-threshold`), stored in the summary.
- **Saturation onset**: the first level with any preemption — the engine evicting running sequences
  because the KV pool is full. Unambiguous, unlike "KV usage above some percentage".
- **`--correlate`**: Pearson r between per-level e2e p95 and each of CPU utilisation, mean KV usage
  and mean queue depth. With five or six levels this is descriptive, not statistical evidence; an
  undefined r (a constant series) is reported as `null`, not zero.
- **Constant-output assertion** and **no-errors assertion**: either failing stops the analysis.

It writes `summary.json` next to the raw file plus a deterministic provenance sidecar, so re-running
the analysis on the same raw data leaves `git diff` empty.

### `scripts/make_numbers.py` — numbers in prose

The README never contains a typed measurement. It contains spans like
`<!--num:cpu-03.knee_concurrency-->...<!--/num-->`; `make numbers` resolves the key as a dotted path
into `data/cpu-03/summary.json` and rewrites the text between the markers. An unknown experiment or
key is a hard error. CI (`numbers.yml`) runs it and fails on any diff, and `make check` runs the same
comparison locally (`tests/test_make_numbers.py`).

## 5. How to run it

Requirements: Docker (a VM with at least 4 CPUs and 6 GB for the sizing above), kind, kubectl, Python
3.10 or newer as `python3` (the macOS system Python is 3.9 and cannot import the tests), and the
engine image:

```bash
git clone https://github.com/Developer1010x/paged-attention-engine ../paged-attention-engine
docker build -t paged-attention-engine:dev ../paged-attention-engine     # weights baked in

make cpu-lane-up      # kind cluster, kind load docker-image, apply, wait for rollout
make exp-cpu-03       # batching sweep        -> data/cpu-03/
make exp-cpu-02       # KV saturation sweep   -> data/cpu-02/   (rolls the engine to NUM_KV_BLOCKS=32)
make cpu-lane-down    # delete the cluster

make dry-run          # the gate for gpu-up: up, tiny live sweep, down, replay of that sweep
```

`ENGINE_SRC` (default `../paged-attention-engine`) must point at the checkout the image was built
from: its commit is recorded in provenance as `vllm_version: n/a — paged-attention-engine <commit>`.
If it cannot be resolved, `cpu_lane.py` refuses to run rather than write a header it cannot vouch
for. Override with `make exp-cpu-02 ENGINE_SRC=/path/to/checkout` or `ENGINE_REF=<commit>`.

Recorded wall-clock times are in section 8.

## 6. Provenance

`tests/test_provenance.py` requires eleven fields on every file under `data/`. On CPU several have no
GPU-world answer, and the header says so instead of leaving them blank: `gpu_model: none (CPU lane)`,
`driver_version`/`cuda_version: none`, `vllm_version: n/a — paged-attention-engine <commit>`.
`model_revision` is the Hugging Face snapshot hash read from inside the running pod, not a tag.
`git_sha` comes from `git describe --dirty`, so a run made from uncommitted code says `-dirty`
rather than pretending to be a clean commit. Extra fields record what a CPU number depends on —
image ID, KV pool size, CPU limit, thread count, load shape, client path, macOS Low Power Mode and
the host's load average at the start. The full table is in [`data/PROVENANCE.md`](../data/PROVENANCE.md).

## 7. Tests (all stdlib `unittest`, all in `make check`)

| Test | What it enforces |
|---|---|
| `test_analyse.TestPercentile`, `TestPearson`, `TestKnee` | the maths on hand-checkable inputs; empty input and undefined r are errors / `None`, never 0 |
| `test_analyse.TestSummarise` | a synthetic recording gives exactly the expected throughput, TTFT, ITL, preemptions and CPU utilisation; a failed request stops the analysis |
| `test_analyse.TestCommittedSummariesReproduce` | every committed `summary.json` equals a fresh analysis of its raw file — a hand-edited or stale summary fails |
| `test_bench.TestMetricsScrape` | parser and pinned-name reduction; malformed lines are errors |
| `test_bench.TestReplayFidelity` | driver against `replay_server` sees the recorded token timings (never early, not more than 0.25 s late) and the replay goes through the same analysis |
| `test_bench.TestCpuLaneProvenance` | the CPU-lane header satisfies `test_provenance.REQUIRED_FIELDS`; an unknown engine commit is refused |
| `test_make_numbers` | placeholders resolve, unknown keys fail, rewriting is idempotent, and the committed README already equals what `make numbers` would write |

## 8. How to read the results

`analyse.py` prints a per-level table and writes `summary.json`; the README's CPU-lane section shows
the recorded tables and headline figures, all inserted by `make numbers`. What to look for:

**CPU-02 (which metric sees saturation).** Read down the columns as concurrency passes the point
where the KV pool fills.

- `kv_usage_max` is the earliest signal — in the recorded run it reached 1.0 one level *before* the
  first preemption, while throughput was still at its peak — and then it is useless, because a
  fraction cannot go above 1: "just full" and "badly overloaded" read the same.
- `waiting_max` (queue depth) and `preemptions` keep growing with the overload, so they measure how
  far past saturation the engine is. Preemption is the engine evicting a running sequence because a
  decode step could not get a block; the sequence is recomputed later, which is wasted work.
- `cpu_util` is the one to distrust. In the recorded run it went *down* as latency went up. It
  measures how much of the CPU quota was used, not whether that work became output.
- `tokens_per_s` falls past saturation: the cost of recomputing evicted sequences.
- The correlation block is descriptive (five levels); `n_levels` is there to keep that visible.

**CPU-03 (where batching stops paying).** `tokens_per_s` rises with concurrency because each forward
pass serves more sequences; the knee is where it stops rising. In the recorded run the knee sat at
`MAX_NUM_SEQS`: beyond it the engine will not admit more sequences into the running batch
(`running_mean` stays just under the cap and `waiting_max` jumps), so extra concurrency only adds
queueing — TTFT and end-to-end latency rise for no throughput. `knee_e2e_p50_ratio` and
`knee_ttft_p95_ratio` put a number on that cost. CPU utilisation was flat across the whole sweep.

**Before quoting anything**, check the provenance header (Low Power Mode, load average) and remember
each level ran once. Run-to-run variation on this laptop is large: an earlier CPU-03 run (sweep to
concurrency 32, overwritten when the sweep was extended to 64) measured noticeably lower throughput
at low concurrency. Non-monotonic neighbours in the tables (for example a level with lower latency
than the one below it) are noise, not findings.

**Recorded wall-clock times** (8 December 2026, the conditions above): `make cpu-lane-up` from no
cluster about 6.5 minutes, most of it copying the 2.4 GB image into the node; `make exp-cpu-03`
about 3.7 minutes; `make exp-cpu-02` about 5 minutes.

## 9. What can go wrong

| Symptom | Cause | Fix |
|---|---|---|
| `TypeError: unsupported operand type(s) for \|` when running tests | `python3` is the macOS system Python 3.9 | put Python 3.10+ first on `PATH` (CI uses 3.12) |
| pod stuck in `ErrImageNeverPull` | image not loaded into the node | `kind load docker-image paged-attention-engine:dev --name llm-serving-lab` (part of `cpu-lane-up`) |
| `cpu_lane: --engine-ref is empty` | `ENGINE_SRC` does not point at a git checkout | pass `ENGINE_SRC=...` or `ENGINE_REF=<commit>` |
| `port-forward exited: ... address already in use` | something already listens on 18080 | stop it, or pass `--local-port` to `cpu_lane.py` |
| pod `OOMKilled` | `NUM_KV_BLOCKS` raised without raising the memory limit | each block costs 16 tokens x 72 KiB for GPT-2 small in fp32 |
| `analyse: completion token count is not constant` | the model reached end-of-text early for some requests | change the prompt seed or length; never drop the assertion |
| `analyse: N failed requests` | 503 during a rollout, port-forward dropped, or a timeout | re-run the experiment; failed data is not analysed |
| warning about client/server version skew | kubectl much newer than the pinned v1.31 node | harmless for the commands used here; recorded in provenance |
| very different numbers on a re-run | Low Power Mode, other workloads, thermal state | compare provenance headers; the lane measures shape, not absolutes |

## 10. Questions to be ready for

- *Why a closed-loop driver?* It is simple and self-limiting, which suits locating saturation. Its
  known flaw is coordinated omission: when the server slows down, the driver slows its sending too,
  so latency under a fixed arrival rate would be worse than measured. An open-loop (Poisson) mode is
  the natural next step for latency SLOs.
- *Why is KV usage not enough as a saturation alarm?* It saturates at 1 and stays there; it cannot
  distinguish "just full" from "badly overloaded". Queue depth and preemption rate can.
- *Why can CPU utilisation lie?* It measures how much of the quota was used, not whether the
  work became output. In CPU-03 it was flat while throughput rose roughly tenfold; in CPU-02 it fell
  while latency exploded and part of the work was recomputing evicted sequences.
- *Why is the CPU-03 knee at `MAX_NUM_SEQS`?* The scheduler admits at most that many sequences into
  the running batch; requests beyond it wait. The knee therefore says "the cap is binding", not "the
  hardware is full" — raising the cap is the next experiment, and vLLM's equivalent setting is the
  first thing to read on the GPU node before interpreting a GPU-03 knee.
- *Why does the port-forward matter?* It is an extra hop per request and per streamed chunk through
  the API server and kubelet; it inflates TTFT and ITL by a roughly constant amount and competes for
  the same VM CPUs as the control plane.
- *What would change on a GPU?* The knee moves far to the right (small batches leave a GPU
  memory-bound, so batching is nearly free for longer) and the KV pool is gigabytes, not a few dozen
  blocks. The method and the metric names carry over; the numbers do not.

# llm-serving-on-k8s: design

This document describes how the implemented parts fit together. For a file-by-file walkthrough of
the CPU lane, see [guide-cpu-lane.md](guide-cpu-lane.md).

## From load to prose

```mermaid
flowchart TD
    L[cpu_lane.py: configure the Deployment and port-forward] --> D[driver.py: send requests]
    D <--> E[paged-attention-engine pod]
    S[metrics_scrape.py] --> E
    D --> R[(data/experiment/raw.jsonl)]
    S --> R
    R --> A[analyse.py]
    A --> J[(summary.json)]
    J --> M[make_numbers.py]
    M --> P[README.md and FINDINGS.md]
```

## Parts

| Path | Responsibility |
|---|---|
| `bench/driver.py` | closed-loop load at each concurrency level |
| `bench/metrics_scrape.py` | read the engine's Prometheus metrics |
| `bench/cpu_lane.py` | everything specific to kind: configuration, port-forward, provenance |
| `bench/replay_server.py` | serve a recorded run back to the driver |
| `scripts/analyse.py` | the only place percentiles are computed |
| `scripts/make_numbers.py` | fill the `<!--num:...-->` spans |
| `k8s/` | kind cluster, fake GPU capacity, scheduling manifests and the engine Deployment |
| `infra/` | placeholders for the GPU node |

## Decisions and trade-offs

- A CPU engine stands in for vLLM, so the harness can be tested before money is spent. Its
  numbers say nothing about GPUs.
- The fake GPU is added by patching node status. This exercises the scheduler but not the device
  plugin.
- `make gpu-up` depends on `make dry-run`, which runs the harness against the engine and against
  a replay of that run.
- The driver and analysis code know nothing about the cluster, so the GPU experiments can reuse
  them.

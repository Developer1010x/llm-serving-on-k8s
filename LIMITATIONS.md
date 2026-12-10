# Limitations

Written first, on purpose, and updated as things are learned rather than at the end. A limitations
section written after the results is a defence; one written before them is a design constraint.

## What one 24 GB card cannot show

- **MIG (Multi-Instance GPU)** — requires A100/H100-class hardware. Can be described, has not been done.
- **vGPU / time-slicing** — the device plugin supports it; not exercised here.
- **Multi-node scheduling, gang scheduling, topology-aware placement** — single node throughout.
- **Tensor or pipeline parallelism** — single card, so a single shard.
- **70B-class serving** — does not fit. Everything here is measured on a model that fits in 24 GB.

## What the laptop-reproducible half does not exercise

`k8s/advertise-capacity.sh` advertises `nvidia.com/gpu` by PATCHing the node's `status.capacity`.
That is a documented Kubernetes mechanism and it is sufficient to reproduce the *scheduling*
behaviour in questions 1 and 2 — the scheduler's arithmetic over extended resources is identical.

It is **not** a device plugin. Specifically it never runs the plugin's `Allocate` step, so:

- nothing is injected into the container (no `NVIDIA_VISIBLE_DEVICES`, no device nodes, no mounts)
- a pod that schedules on the laptop would find no GPU inside it
- plugin registration, `ListAndWatch` health reporting, and device-failure handling are untested

`make exp-validate` (not yet implemented) will replay the same manifests against the real, version-pinned upstream plugin on
the k3s GPU node and report the result as an N-of-M table. Any assertion that does not reproduce
is named here rather than dropped.

## What the CPU lane does not show

The CPU lane (`make exp-cpu-02`, `make exp-cpu-03`; `docs/guide-cpu-lane.md`) runs the
[paged-attention-engine](https://github.com/Developer1010x/paged-attention-engine) on kind as a
stand-in for vLLM on the GPU. It exercises the same questions and the same harness, not the same
system:

- **CPU is not GPU.** The cost of one decode step, and how it grows with batch size, depend on the
  hardware, the kernels and the model, so the throughput-versus-concurrency curve and its knee on a
  GPU will differ from the CPU's. In `CPU-03` the knee was set by `MAX_NUM_SEQS`, a configuration
  value, before the CPU ran out of headroom; on a GPU a different limit may arrive first. Only the
  *method* and the *direction* of an effect transfer; no CPU number predicts a GPU number.
- **GPT-2 small, fp32, reference attention.** A model far smaller than anything the GPU half serves,
  and an engine whose attention is a readable PyTorch gather rather than a fused kernel.
- **Laptop noise.** Recorded runs were taken with macOS Low Power Mode on, on a shared machine with
  other workloads running, inside a Docker VM. Each concurrency level ran once: there are no repeats
  and no confidence intervals, so small differences between neighbouring levels are not findings.
- **Client path.** The load arrives through `kubectl port-forward` (host -> API server -> kubelet ->
  pod), not through a Service from inside the cluster. It adds latency per request and per token.
- **Closed loop.** The driver sends a new request only when one finishes, so it under-reports the
  latency an open-loop (arrival-rate) workload would see once the server falls behind
  (coordinated omission). Fine for locating saturation; not a latency SLO measurement.
- **Small saturation sweep.** CPU-02 lowers `NUM_KV_BLOCKS` until a handful of sequences fill the
  cache, so saturation arrives at single-digit concurrency instead of hundreds.

## Divergences found between the laptop half and real hardware

_None recorded yet — `make exp-validate` has not been run._

## Infrastructure caveats

_To be completed. If the AWS G-instance quota is not granted in time, the OpenTofu module ships
plan-verified but never applied, and that sentence belongs here in plain words rather than in a
footnote._

## What the cost figure is and is not

The cost-per-million-output-tokens figure, once measured, is: one model, one instance type, one
region, one workload shape, at one moment's billed rate, at measured peak throughput. It is not a
build-versus-buy recommendation and there is deliberately no vendor comparison table here.

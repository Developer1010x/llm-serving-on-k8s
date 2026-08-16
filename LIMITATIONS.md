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

`make exp-validate` replays the same manifests against the real, version-pinned upstream plugin on
the k3s GPU node and reports the result as an N-of-M table. Any assertion that does not reproduce
is named here rather than dropped.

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

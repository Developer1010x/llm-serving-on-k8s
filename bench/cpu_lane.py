#!/usr/bin/env python3
"""cpu_lane — run one CPU-lane experiment against the paged-attention-engine on kind.

Part of the CPU lane implemented in Dec 2026; walkthrough in docs/guide-cpu-lane.md.

Stdlib only; shells out to kubectl, git and docker. The Kubernetes-specific glue lives here so
that bench/driver.py stays engine- and cluster-agnostic. In order:

  1. set NUM_KV_BLOCKS on deployment/paged-engine (a rollout only if it changed) and wait for it
  2. `kubectl port-forward svc/paged-engine` and wait for /readyz to return 200
  3. collect the provenance header tests/test_provenance.py requires, plus CPU-lane context
  4. run the sweep with bench/driver.py, reading the pod's cgroup CPU counters at every level
     boundary so analyse.py can compute CPU utilisation per level
  5. stop the port-forward

Every kubectl call names --context explicitly, so it cannot land on whatever cluster happens to be
the current context.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

import driver  # sibling module: bench/ is on sys.path when run as a script

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEPLOY = "deployment/paged-engine"


def run(*cmd: str) -> str:
    """Run a command; a non-zero exit is an error with the command's stderr, never ignored."""
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise SystemExit(f"cpu_lane: {' '.join(cmd)} failed ({out.returncode}): {out.stderr.strip()}")
    return out.stdout.strip()


class Cluster:
    def __init__(self, context: str) -> None:
        self.context = context

    def kubectl(self, *args: str) -> str:
        return run("kubectl", "--context", self.context, *args)

    def env(self, name: str) -> str:
        path = f'{{.spec.template.spec.containers[0].env[?(@.name=="{name}")].value}}'
        return self.kubectl("get", DEPLOY, "-o", f"jsonpath={path}")

    def set_num_kv_blocks(self, blocks: int) -> None:
        if self.env("NUM_KV_BLOCKS") == str(blocks):
            print(f"cpu_lane: NUM_KV_BLOCKS already {blocks}", file=sys.stderr)
        else:
            print(f"cpu_lane: setting NUM_KV_BLOCKS={blocks} (rollout)", file=sys.stderr)
            self.kubectl("set", "env", DEPLOY, f"NUM_KV_BLOCKS={blocks}")
        self.kubectl("rollout", "status", DEPLOY, "--timeout=300s")

    def cpu_limit_cores(self) -> float:
        raw = self.kubectl("get", DEPLOY, "-o",
                           "jsonpath={.spec.template.spec.containers[0].resources.limits.cpu}")
        return parse_cpu_quantity(raw)

    def cpu_probe(self) -> dict:
        """The engine container's own cgroup v2 CPU counters (cumulative)."""
        stat = parse_cpu_stat(self.kubectl("exec", DEPLOY, "--", "cat", "/sys/fs/cgroup/cpu.stat"))
        return {"cpu_usage_usec": stat["usage_usec"],
                "cpu_throttled_usec": stat.get("throttled_usec", 0),
                "cpu_nr_throttled": stat.get("nr_throttled", 0)}

    def model_revision(self, model: str) -> str:
        """The snapshot hash of the weights baked into the image — the HF cache directory name."""
        cache = f"/opt/hf/hub/models--{model.replace('/', '--')}/snapshots"
        snaps = self.kubectl("exec", DEPLOY, "--", "ls", cache).split()
        if len(snaps) != 1:
            raise SystemExit(f"cpu_lane: expected exactly one snapshot under {cache}, found {snaps}")
        return snaps[0]

    def server_version(self) -> str:
        return json.loads(self.kubectl("version", "-o", "json"))["serverVersion"]["gitVersion"]


def parse_cpu_quantity(raw: str) -> float:
    """Kubernetes CPU quantity: "3" -> 3.0, "2500m" -> 2.5."""
    raw = raw.strip()
    if not raw:
        raise ValueError("no CPU limit set — CPU utilisation would have no denominator")
    return float(raw[:-1]) / 1000 if raw.endswith("m") else float(raw)


def parse_cpu_stat(text: str) -> dict[str, int]:
    """cgroup v2 cpu.stat: `key value` per line."""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    if "usage_usec" not in out:
        raise ValueError(f"not a cgroup v2 cpu.stat (no usage_usec): {text[:200]!r}")
    return out


def low_power_mode() -> str:
    """macOS Low Power Mode, read from `pmset -g` rather than remembered."""
    if not shutil.which("pmset"):
        return "unknown (pmset not available)"
    for line in run("pmset", "-g").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == "lowpowermode":
            return "on" if parts[1] == "1" else "off"
    return "unknown (not reported by pmset)"


def host_description() -> str:
    if platform.system() == "Darwin":
        model = run("sysctl", "-n", "hw.model")
        cpu = run("sysctl", "-n", "machdep.cpu.brand_string")
        return f"{cpu} ({model}), macOS {platform.mac_ver()[0]}"
    return f"{platform.machine()} {platform.system()} {platform.release()}"


def docker_vm() -> str:
    info = json.loads(run("docker", "info", "--format", "{{json .}}"))
    return f"{info['NCPU']} CPU / {info['MemTotal'] / 2**30:.1f} GiB ({info.get('OperatingSystem', '?')})"


def build_provenance(*, timestamp_utc: str, git_sha: str, command: str, engine_ref: str,
                     k8s_version: str, kind_version: str, model_name: str, model_revision: str,
                     host: str, vm: str, extra: dict) -> dict:
    """The header tests/test_provenance.py requires, filled in honestly for a CPU run: there is no
    GPU, driver, CUDA or vLLM, and the fields say so rather than being left blank."""
    if not engine_ref:
        raise SystemExit("cpu_lane: --engine-ref is empty; set ENGINE_SRC or ENGINE_REF "
                         "to the paged-attention-engine commit the image was built from")
    return {
        "timestamp_utc": timestamp_utc,
        "git_sha": git_sha,
        "command": command,
        "instance_type": f"laptop-kind: {host}; Docker VM {vm}",
        "gpu_model": "none (CPU lane)",
        "driver_version": "none",
        "cuda_version": "none",
        "vllm_version": f"n/a — paged-attention-engine {engine_ref}",
        "k8s_version": f"{k8s_version} (kind {kind_version})",
        "model_name": model_name,
        "model_revision": model_revision,
        **extra,
    }


class PortForward:
    def __init__(self, context: str, local_port: int) -> None:
        self.url = f"http://127.0.0.1:{local_port}"
        self.proc = subprocess.Popen(
            ["kubectl", "--context", context, "port-forward", "svc/paged-engine",
             f"{local_port}:8000"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )

    def wait_ready(self, timeout: float = 120.0) -> None:
        deadline = time.monotonic() + timeout
        last = "no response"
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"cpu_lane: port-forward exited: {self.proc.stderr.read()}")
            try:
                with urllib.request.urlopen(self.url + "/readyz", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
            except OSError as e:
                last = str(e)
            time.sleep(1)
        raise SystemExit(f"cpu_lane: engine not ready after {timeout:.0f}s ({last})")

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(timeout=10)


def main() -> int:
    ap = argparse.ArgumentParser(description="run one CPU-lane sweep against the engine on kind")
    ap.add_argument("--context", required=True, help="kubectl context, e.g. kind-llm-serving-lab")
    ap.add_argument("--engine-ref", required=True, help="paged-attention-engine commit of the image")
    ap.add_argument("--image", required=True, help="engine image tag loaded into kind")
    ap.add_argument("--experiment", required=True)
    ap.add_argument("--command", required=True, help="recorded verbatim as provenance.command")
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--num-kv-blocks", type=int, required=True)
    ap.add_argument("--concurrency", required=True)
    ap.add_argument("--requests-per-level", type=int, default=16)
    ap.add_argument("--prompt-tokens", type=int, required=True)
    ap.add_argument("--max-tokens", type=int, required=True)
    ap.add_argument("--local-port", type=int, default=18080)
    args = ap.parse_args()

    cluster = Cluster(args.context)
    cluster.set_num_kv_blocks(args.num_kv_blocks)
    model = cluster.env("MODEL")
    pf = PortForward(args.context, args.local_port)
    try:
        pf.wait_ready()
        extra = {
            "experiment": args.experiment,
            "engine_image": args.image,
            "engine_image_id": run("docker", "image", "inspect", "--format", "{{.Id}}", args.image),
            "num_kv_blocks": args.num_kv_blocks,
            "block_size": int(cluster.env("BLOCK_SIZE")),
            "max_num_seqs": int(cluster.env("MAX_NUM_SEQS")),
            "omp_num_threads": cluster.env("OMP_NUM_THREADS"),
            "cpu_limit_cores": cluster.cpu_limit_cores(),
            "concurrency_levels": args.concurrency,
            "requests_per_level": args.requests_per_level,
            "prompt_tokens": args.prompt_tokens,
            "max_tokens": args.max_tokens,
            "temperature": 0,
            "client_path": "kubectl port-forward from the host to svc/paged-engine",
            "kubectl_client_version": json.loads(
                run("kubectl", "version", "--client", "-o", "json"))["clientVersion"]["gitVersion"],
            "host_low_power_mode": low_power_mode(),
            "host_load_avg_1_5_15_at_start": [round(x, 2) for x in os.getloadavg()],
            "host_note": "shared laptop, other workloads running; not an isolated benchmark host",
        }
        prov = build_provenance(
            timestamp_utc=driver.utc_now(),
            git_sha=run("git", "-C", str(ROOT), "describe", "--always", "--dirty", "--abbrev=7"),
            command=args.command,
            engine_ref=args.engine_ref,
            k8s_version=cluster.server_version(),
            kind_version=run("kind", "version").split()[1],
            model_name=model,
            model_revision=cluster.model_revision(model),
            host=host_description(),
            vm=docker_vm(),
            extra=extra,
        )
        levels = [int(x) for x in args.concurrency.split(",")]
        failures = driver.run_sweep(
            pf.url, levels, args.requests_per_level, args.prompt_tokens, args.max_tokens,
            args.out, prov, cpu_probe=cluster.cpu_probe,
        )
    finally:
        pf.close()
    print(f"cpu_lane: wrote {args.out} ({failures} failed requests)", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

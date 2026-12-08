#!/usr/bin/env python3
"""The only place in this repository where a percentile or a correlation is ever computed.

Centralised on purpose: one implementation, unit-tested in tests/test_analyse.py, used by both
the live run and the replay. A percentile computed inline in three places is three chances to
be quietly wrong.

Implemented in Dec 2026 as part of the CPU lane; walkthrough in docs/guide-cpu-lane.md.
Stdlib only. Input is a raw JSONL written by bench/driver.py; output is summary.json next to it
(plus its provenance sidecar), which is what scripts/make_numbers.py reads. It provides:
  - percentiles p50/p90/p99 over per-request TTFT and inter-token latency (and e2e p50/p95/p99)
  - --correlate : Pearson r(CPU util, p95 latency) vs r(KV-cache util, p95) vs r(queue depth, p95),
    across the concurrency levels of one sweep, with p95 latency = per-level e2e p95
  - knee detection over the concurrency sweep
  - an assertion that output token count per request is CONSTANT across the sweep, because
    tokens/sec is trivially inflated by generating fewer tokens

Percentile definition: linear interpolation between closest ranks (the same as numpy's default
"linear" method), stated here because "p99" means different numbers under different definitions.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def percentile(values: list[float], q: float) -> float:
    """q in [0, 100]. Linear interpolation between closest ranks."""
    if not values:
        raise ValueError("percentile of an empty list")
    if not 0 <= q <= 100:
        raise ValueError(f"q must be in [0, 100], got {q}")
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson r, or None when it is undefined (fewer than 3 points, or either side constant).
    None is reported as such — an undefined correlation is not a zero correlation."""
    if len(xs) != len(ys):
        raise ValueError("pearson: length mismatch")
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)


def knee(points: list[tuple[int, float]], threshold: float = 0.10) -> int | None:
    """The concurrency after which the next step of the sweep buys less than `threshold` extra
    throughput: the first c_i with T(c_{i+1}) / T(c_i) < 1 + threshold. None if never reached.
    With a doubling sweep this reads: "doubling concurrency beyond c bought < 10% more tokens/s"."""
    pts = sorted(points)
    for (c, t), (_c_next, t_next) in itertools.pairwise(pts):
        if t <= 0:
            raise ValueError(f"non-positive throughput at concurrency {c}")
        if t_next / t < 1 + threshold:
            return c
    return None


def assert_constant_output(requests: list[dict]) -> int:
    counts = {r["completion_tokens"] for r in requests}
    if len(counts) != 1:
        raise SystemExit(
            f"analyse: completion token count is not constant across the sweep: {sorted(counts)}. "
            "tokens/sec would be inflated by the shorter requests; fix the workload "
            "(e.g. a prompt that does not reach EOS) before reading any throughput."
        )
    return counts.pop()


def load(path: pathlib.Path) -> tuple[dict, list[dict]]:
    with path.open() as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    if not records or records[0].get("record_type") != "provenance":
        raise SystemExit(f"analyse: {path} does not start with a provenance record")
    return records[0], records[1:]


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _r(x: float | None, nd: int) -> float | None:
    return None if x is None else round(x, nd)


def summarise_level(c: int, start: dict, end: dict, reqs: list[dict], samples: list[dict],
                    cpu_limit: float | None) -> dict:
    wall = end["t"] - start["t"]
    ttft = [r["token_times_s"][0] for r in reqs]
    itl = [b - a for r in reqs for a, b in itertools.pairwise(r["token_times_s"])]
    e2e = [r["e2e_s"] for r in reqs]
    tokens = sum(r["completion_tokens"] for r in reqs)
    vals = [s["values"] for s in samples if "values" in s]
    level = {
        "concurrency": c,
        "requests": len(reqs),
        "wall_s": round(wall, 3),
        "tokens_per_s": round(tokens / wall, 2),
        "requests_per_s": round(len(reqs) / wall, 3),
        "ttft_p50_s": round(percentile(ttft, 50), 4),
        "ttft_p90_s": round(percentile(ttft, 90), 4),
        "ttft_p95_s": round(percentile(ttft, 95), 4),
        "ttft_p99_s": round(percentile(ttft, 99), 4),
        "itl_p50_s": round(percentile(itl, 50), 4) if itl else None,
        "itl_p90_s": round(percentile(itl, 90), 4) if itl else None,
        "itl_p99_s": round(percentile(itl, 99), 4) if itl else None,
        "e2e_p50_s": round(percentile(e2e, 50), 4),
        "e2e_p95_s": round(percentile(e2e, 95), 4),
        "e2e_p99_s": round(percentile(e2e, 99), 4),
        "metrics_samples": len(vals),
        "running_mean": _r(_mean([v["running"] for v in vals if "running" in v]), 2),
        "waiting_mean": _r(_mean([v["waiting"] for v in vals if "waiting" in v]), 2),
        "waiting_max": max((v["waiting"] for v in vals if "waiting" in v), default=None),
        "kv_usage_mean": _r(_mean([v["kv_usage"] for v in vals if "kv_usage" in v]), 3),
        "kv_usage_max": _r(max((v["kv_usage"] for v in vals if "kv_usage" in v), default=None), 3),
    }
    m0, m1 = start.get("metrics", {}), end.get("metrics", {})
    if "preemptions_total" in m0 and "preemptions_total" in m1:
        level["preemptions"] = int(m1["preemptions_total"] - m0["preemptions_total"])
    if cpu_limit and "cpu_usage_usec" in start and "cpu_usage_usec" in end:
        cpu_s = (end["cpu_usage_usec"] - start["cpu_usage_usec"]) / 1e6
        level["cpu_util"] = round(cpu_s / wall / cpu_limit, 3)
        level["cpu_throttled_s"] = round(
            (end.get("cpu_throttled_usec", 0) - start.get("cpu_throttled_usec", 0)) / 1e6, 3)
    return level


def summarise(path: pathlib.Path, correlate: bool = False, knee_threshold: float = 0.10) -> dict:
    prov, records = load(path)
    starts = {r["concurrency"]: r for r in records if r["record_type"] == "level_start"}
    ends = {r["concurrency"]: r for r in records if r["record_type"] == "level_end"}
    reqs = [r for r in records if r["record_type"] == "request"]
    samples = [r for r in records if r["record_type"] == "metrics"]
    errors = [r for r in reqs if r["error"]]
    if errors:
        raise SystemExit(f"analyse: {len(errors)} failed requests, first: {errors[0]['error']}")
    if not reqs:
        raise SystemExit(f"analyse: {path} has no request records")
    per_request = assert_constant_output(reqs)
    cpu_limit = prov.get("cpu_limit_cores")

    levels = {}
    for c in sorted(starts):
        lvl_reqs = [r for r in reqs if r["concurrency"] == c]
        lvl_samples = [s for s in samples if s.get("concurrency") == c]
        levels[f"c{c}"] = summarise_level(c, starts[c], ends[c], lvl_reqs, lvl_samples, cpu_limit)

    ordered = [levels[f"c{c}"] for c in sorted(starts)]
    best = max(ordered, key=lambda lv: lv["tokens_per_s"])
    first = ordered[0]
    k = knee([(lv["concurrency"], lv["tokens_per_s"]) for lv in ordered], knee_threshold)
    summary = {
        "experiment": prov.get("experiment", path.parent.name),
        "source": path.name,
        "analysis": {"correlate": correlate, "knee_threshold": knee_threshold,
                     "percentile_method": "linear interpolation between closest ranks"},
        "completion_tokens_per_request": per_request,
        "levels": levels,
        "concurrency_max": ordered[-1]["concurrency"],
        "max_tokens_per_s": best["tokens_per_s"],
        "max_tokens_per_s_concurrency": best["concurrency"],
        "throughput_gain_at_best": round(best["tokens_per_s"] / first["tokens_per_s"], 2),
        "knee_concurrency": k,
        "saturation_onset_concurrency": next(
            (lv["concurrency"] for lv in ordered if lv.get("preemptions", 0) > 0), None),
        "preemptions_total": sum(lv.get("preemptions", 0) for lv in ordered),
    }
    cpu = [lv["cpu_util"] for lv in ordered if "cpu_util" in lv]
    if cpu:
        summary["cpu_util_min"], summary["cpu_util_max"] = min(cpu), max(cpu)
    if k is not None:
        at, nxt = levels[f"c{k}"], ordered[ordered.index(levels[f"c{k}"]) + 1]
        summary["knee_next_concurrency"] = nxt["concurrency"]
        summary["knee_throughput_ratio"] = round(nxt["tokens_per_s"] / at["tokens_per_s"], 3)
        summary["knee_e2e_p50_ratio"] = round(nxt["e2e_p50_s"] / at["e2e_p50_s"], 3)
        summary["knee_ttft_p95_ratio"] = round(nxt["ttft_p95_s"] / at["ttft_p95_s"], 3)
    if correlate:
        p95 = [lv["e2e_p95_s"] for lv in ordered]
        corr = {"n_levels": len(ordered)}
        for key in ("cpu_util", "kv_usage_mean", "waiting_mean"):
            xs = [lv.get(key) for lv in ordered]
            corr[key] = None if None in xs else _r(pearson(xs, p95), 3)
        summary["correlation_with_e2e_p95"] = corr
    return summary


def write(path: pathlib.Path, summary: dict, argv: list[str]) -> pathlib.Path:
    prov, _ = load(path)
    out = path.parent / "summary.json"
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    # Deterministic sidecar: re-running the analysis on the same raw file changes nothing in git.
    side = {k: v for k, v in prov.items() if k != "record_type"}
    side["raw_command"] = prov.get("command", "")
    side["command"] = " ".join(["python3", "scripts/analyse.py", *argv])
    side["derived_from"] = path.name
    sidecar = out.with_suffix(".json.provenance.json")
    sidecar.write_text(json.dumps(side, indent=2, sort_keys=True) + "\n")
    return out


def render(summary: dict) -> str:
    cols = ["concurrency", "requests", "tokens_per_s", "ttft_p50_s", "ttft_p95_s", "itl_p50_s",
            "itl_p99_s", "e2e_p95_s", "running_mean", "waiting_max", "kv_usage_max",
            "preemptions", "cpu_util"]
    lines = [" ".join(f"{c:>12}" for c in cols)]
    for lv in summary["levels"].values():
        lines.append(" ".join(f"{lv.get(c)!s:>12}" for c in cols))
    keys = ["completion_tokens_per_request", "max_tokens_per_s", "max_tokens_per_s_concurrency",
            "knee_concurrency", "knee_throughput_ratio", "knee_e2e_p50_ratio",
            "saturation_onset_concurrency", "preemptions_total", "correlation_with_e2e_p95"]
    lines += [f"{k}: {summary[k]}" for k in keys if k in summary]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="summarise a bench/driver.py recording")
    ap.add_argument("raw", type=pathlib.Path)
    ap.add_argument("--correlate", action="store_true")
    ap.add_argument("--knee-threshold", type=float, default=0.10)
    args = ap.parse_args()
    summary = summarise(args.raw, args.correlate, args.knee_threshold)
    out = write(args.raw, summary, sys.argv[1:])
    print(render(summary))
    print(f"analyse: wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

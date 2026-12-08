#!/usr/bin/env python3
"""metrics_scrape — read the serving engine's Prometheus /metrics and keep the series that matter.

Part of the CPU lane implemented in Dec 2026; walkthrough in docs/guide-cpu-lane.md.

Stdlib only. It does three things:

  parse(text)            Prometheus text exposition (format 0.0.4) -> list of (name, labels, value)
  snapshot(url, prefix)  one scrape, reduced to the PINNED series below, as {short_name: value}
  Sampler                a background thread that takes a snapshot every `interval` seconds

Metric names are pinned verbatim, next to the version they were read from, as docs/runbook.md
requires — never written from memory. The paged-attention-engine names were read from its
GET /metrics at commit 249df30. They deliberately mirror vLLM's v1 names with `vllm:` swapped for
`paged_engine:`; the vLLM entry is NOT yet confirmed against a running vLLM and must be re-read from
the GPU node's /metrics on day one (runbook), then this table updated with the vLLM version.

Usage:  python3 bench/metrics_scrape.py http://127.0.0.1:18080 [--prefix paged_engine:]
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
import urllib.request

# short name -> metric name without prefix. Gauges and counters only: histograms are derived
# client-side from per-token timestamps (bench/driver.py), so the scrape never needs buckets.
PINNED = {
    "running": "num_requests_running",          # gauge
    "waiting": "num_requests_waiting",          # gauge; the engine counts preempted requests here
    "kv_usage": "kv_cache_usage_perc",          # gauge; a 0-1 fraction despite the name
    "preemptions_total": "num_preemptions_total",  # counter
    "prompt_tokens_total": "prompt_tokens_total",  # counter
    "generation_tokens_total": "generation_tokens_total",  # counter
    "num_kv_blocks": "num_kv_blocks",           # gauge; paged-attention-engine only
    "kv_block_size": "kv_block_size",           # gauge; paged-attention-engine only
}
PREFIXES = {
    "paged_engine:": "paged-attention-engine 249df30 (read from /metrics)",
    "vllm:": "NOT YET CONFIRMED — re-read on the GPU node before trusting",
}

_LINE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)"
    r"(?:\{(?P<labels>.*)\})?"
    r"\s+(?P<value>\S+)(?:\s+\S+)?$"   # optional trailing timestamp is ignored
)
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse(text: str) -> list[tuple[str, dict[str, str], float]]:
    """Parse Prometheus text format. Comments and blank lines are skipped; a malformed sample line
    is an error, not a silent skip, because a dropped series looks exactly like a zero."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            raise ValueError(f"unparseable metrics line: {raw!r}")
        labels = {
            k: v.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
            for k, v in _LABEL.findall(m.group("labels") or "")
        }
        out.append((m.group("name"), labels, float(m.group("value"))))
    return out


def reduce(samples: list[tuple[str, dict[str, str], float]], prefix: str) -> dict[str, float]:
    """Keep the PINNED series. Series with several label sets (none of the pinned ones, today) are
    summed. A pinned series that is absent is left out rather than reported as 0."""
    wanted = {prefix + full: short for short, full in PINNED.items()}
    values: dict[str, float] = {}
    for name, _labels, value in samples:
        short = wanted.get(name)
        if short is not None:
            values[short] = values.get(short, 0.0) + value
    return values


def fetch(url: str, timeout: float = 5.0) -> str:
    with urllib.request.urlopen(url.rstrip("/") + "/metrics", timeout=timeout) as resp:
        return resp.read().decode()


def snapshot(url: str, prefix: str = "paged_engine:") -> dict[str, float]:
    return reduce(parse(fetch(url)), prefix)


class Sampler(threading.Thread):
    """Scrape every `interval` seconds until stop(). Each sample is
    {"t": seconds since t0 (monotonic), "values": {...}} or, on failure, {"t", "error"} — a failed
    scrape is recorded, never dropped, so a gap in the series is visible as a gap."""

    def __init__(self, url: str, t0: float, interval: float = 1.0, prefix: str = "paged_engine:"):
        super().__init__(daemon=True)
        self.url, self.t0, self.interval, self.prefix = url, t0, interval, prefix
        self.samples: list[dict] = []
        self.context: dict = {}       # merged into each sample (e.g. the current concurrency)
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            t = time.monotonic() - self.t0
            try:
                rec = {"t": round(t, 4), "values": snapshot(self.url, self.prefix)}
            except (OSError, ValueError) as e:
                rec = {"t": round(t, 4), "error": f"{type(e).__name__}: {e}"}
            rec.update(self.context)
            self.samples.append(rec)
            self._stop_event.wait(self.interval)

    def stop(self) -> list[dict]:
        self._stop_event.set()
        self.join(timeout=10)
        return self.samples


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url", help="base URL of the engine, e.g. http://127.0.0.1:18080")
    ap.add_argument("--prefix", default="paged_engine:", choices=sorted(PREFIXES))
    args = ap.parse_args()
    print(json.dumps(snapshot(args.url, args.prefix), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

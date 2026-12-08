#!/usr/bin/env python3
"""driver — closed-loop load generator for an OpenAI-style /v1/completions endpoint.

Part of the CPU lane implemented in Dec 2026; walkthrough in docs/guide-cpu-lane.md.

Stdlib only. Engine-agnostic: the same code drives the paged-attention-engine on kind, vLLM on
the GPU node, and bench/replay_server.py serving a recording.

For each concurrency level C it runs C worker threads that each send a streaming request, wait
for it to finish, and immediately send the next (closed loop), until the level's request quota
is used up. Every request is recorded raw:

  token_times_s   seconds from sending the request to the arrival of each streamed token
  e2e_s           seconds from sending the request to the end of the stream
  completion_tokens, finish_reason, error

It deliberately computes no statistics. TTFT is token_times_s[0], inter-token latency is the
difference of consecutive entries, and every percentile is computed in scripts/analyse.py — the
one place a percentile is allowed to exist.

Every request uses the same prompt (fixed token ids) and temperature 0, so every request does
the same work and asks for the same number of tokens. scripts/analyse.py asserts the number of
generated tokens really is constant, because tokens/sec is trivially inflated by generating fewer.

Output: one JSONL file, first line {"record_type": "provenance", ...}, then level_start /
request / level_end records in order, then the metrics samples taken during the sweep.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

import metrics_scrape  # sibling module: bench/ is on sys.path when run as a script

EOS_TOKEN_ID = 50256  # GPT-2 <|endoftext|>; kept out of the prompt


def make_prompt(n_tokens: int, seed: int = 0) -> list[int]:
    """A fixed, seeded prompt of token ids. Token ids rather than text so the prompt length is
    exact and does not depend on a tokenizer."""
    rng = random.Random(seed)
    return [rng.randrange(256, EOS_TOKEN_ID) for _ in range(n_tokens)]


def stream_completion(url: str, prompt: list[int], max_tokens: int, timeout: float = 600.0) -> dict:
    """Send one streaming completion and timestamp every token as it arrives."""
    body = json.dumps(
        {"prompt": prompt, "max_tokens": max_tokens, "temperature": 0, "stream": True}
    ).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/v1/completions", data=body, headers={"Content-Type": "application/json"}
    )
    times: list[float] = []
    finish_reason, error, done = None, None, False
    t_send = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:  # SSE: one `data: {...}` line per token, then `data: [DONE]`
                line = raw.strip()
                if not line.startswith(b"data: "):
                    continue
                payload = line[len(b"data: "):]
                if payload == b"[DONE]":
                    done = True
                    break
                obj = json.loads(payload)
                if "error" in obj:
                    error = f"stream error: {obj['error']}"
                    break
                times.append(round(time.monotonic() - t_send, 6))
                finish_reason = obj["choices"][0].get("finish_reason") or finish_reason
    except urllib.error.HTTPError as e:
        error = f"HTTP {e.code}: {e.read(200).decode(errors='replace').strip()}"
    except (OSError, ValueError, KeyError) as e:
        error = f"{type(e).__name__}: {e}"
    if error is None and not done:
        error = "stream ended without [DONE]"
    return {
        "prompt_tokens": len(prompt),
        "max_tokens": max_tokens,
        "completion_tokens": len(times),
        "token_times_s": times,
        "e2e_s": round(time.monotonic() - t_send, 6),
        "finish_reason": finish_reason,
        "error": error,
    }


def run_level(url: str, concurrency: int, n_requests: int, prompt: list[int], max_tokens: int,
              t0: float, timeout: float = 600.0) -> list[dict]:
    """Closed loop: `concurrency` workers share a quota of `n_requests`."""
    lock = threading.Lock()
    issued = 0
    records: list[dict] = []

    def worker(worker_id: int) -> None:
        nonlocal issued
        while True:
            with lock:
                if issued >= n_requests:
                    return
                idx = issued
                issued += 1
            t_start = time.monotonic() - t0
            rec = stream_completion(url, prompt, max_tokens, timeout)
            rec.update(record_type="request", concurrency=concurrency, idx=idx,
                       worker=worker_id, t_start=round(t_start, 6))
            with lock:
                records.append(rec)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(concurrency)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return sorted(records, key=lambda r: r["idx"])


def _snapshot(url: str, prefix: str) -> dict:
    try:
        return {"metrics": metrics_scrape.snapshot(url, prefix)}
    except (OSError, ValueError) as e:
        return {"metrics_error": f"{type(e).__name__}: {e}"}


def run_sweep(url: str, levels: list[int], requests_per_level: int, prompt_tokens: int,
              max_tokens: int, out: pathlib.Path, provenance: dict,
              metrics_prefix: str = "paged_engine:", metrics_interval: float = 1.0,
              cpu_probe: Callable[[], dict] | None = None, timeout: float = 600.0) -> int:
    """Run the whole sweep and write the JSONL. Returns the number of failed requests."""
    prompt = make_prompt(prompt_tokens)
    out.parent.mkdir(parents=True, exist_ok=True)
    failures = 0
    with out.open("w") as fh:
        def emit(rec: dict) -> None:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
            fh.flush()

        emit({"record_type": "provenance", **provenance})
        t0 = time.monotonic()
        # One untimed request first: the first forward pass pays one-off costs (allocator,
        # thread-pool start-up) that belong to no concurrency level.
        warm = stream_completion(url, prompt, max_tokens, timeout)
        emit({"record_type": "warmup", **warm})
        if warm["error"]:
            raise SystemExit(f"driver: warm-up request failed: {warm['error']}")

        sampler = metrics_scrape.Sampler(url, t0, metrics_interval, metrics_prefix)
        sampler.start()
        for c in levels:
            n = max(requests_per_level, 2 * c)  # every worker gets at least two requests
            sampler.context = {"concurrency": c}
            start = {"record_type": "level_start", "concurrency": c, "requests": n,
                     "t": round(time.monotonic() - t0, 6), **_snapshot(url, metrics_prefix)}
            if cpu_probe:
                start.update(cpu_probe())
            emit(start)
            records = run_level(url, c, n, prompt, max_tokens, t0, timeout)
            end = {"record_type": "level_end", "concurrency": c,
                   "t": round(time.monotonic() - t0, 6), **_snapshot(url, metrics_prefix)}
            if cpu_probe:
                end.update(cpu_probe())
            for rec in records:
                emit(rec)
            emit(end)
            bad = sum(1 for r in records if r["error"])
            failures += bad
            print(f"driver: concurrency={c} requests={n} wall_s={end['t'] - start['t']:.1f} "
                  f"errors={bad}", file=sys.stderr)
        sampler.context = {}
        for s in sampler.stop():
            emit({"record_type": "metrics", **s})
    return failures


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def main() -> int:
    ap = argparse.ArgumentParser(description="closed-loop streaming load driver")
    ap.add_argument("--url", required=True, help="base URL, e.g. http://127.0.0.1:18080")
    ap.add_argument("--concurrency", required=True, help="comma-separated levels, e.g. 1,2,4,8")
    ap.add_argument("--requests-per-level", type=int, default=16)
    ap.add_argument("--prompt-tokens", type=int, default=32)
    ap.add_argument("--max-tokens", type=int, default=32)
    ap.add_argument("--metrics-prefix", default="paged_engine:", choices=sorted(metrics_scrape.PREFIXES))
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--provenance-json", type=pathlib.Path,
                    help="JSON object merged into the provenance header")
    ap.add_argument("--command", default=" ".join(sys.argv), help="recorded as provenance.command")
    args = ap.parse_args()
    prov = {"timestamp_utc": utc_now(), "command": args.command, "target_url": args.url}
    if args.provenance_json:
        prov.update(json.loads(args.provenance_json.read_text()))
    levels = [int(x) for x in args.concurrency.split(",")]
    failures = run_sweep(args.url, levels, args.requests_per_level, args.prompt_tokens,
                         args.max_tokens, args.out, prov, args.metrics_prefix)
    print(f"driver: wrote {args.out} ({failures} failed requests)", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

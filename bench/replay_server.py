#!/usr/bin/env python3
"""replay_server — serve a recorded run back over HTTP, with the recorded timings.

Part of the CPU lane implemented in Dec 2026; walkthrough in docs/guide-cpu-lane.md.

Stdlib only. Input is a JSONL file written by bench/driver.py. The server speaks the same surface
the driver and the scraper use, so the whole analysis path can be re-run without the engine, a
cluster or a GPU — in CI, or months after the hardware was handed back:

  POST /v1/completions   the Nth request received is answered with the Nth recorded request (in
                         recorded order, wrapping round): with stream=true, each token is sent at
                         its recorded offset from the moment the request arrived, then
                         `data: [DONE]`; without stream, one JSON body after the recorded e2e time.
                         Recorded errors are replayed as HTTP 503.
  GET /metrics           the recorded metrics sample whose time offset is the latest one not after
                         the time since the server started, rendered as Prometheus text.
  GET /healthz /readyz   200.

What a replay preserves: the per-request token timing and the metrics time series. What it does
NOT preserve: the engine's response to load. Replayed requests are answered with recorded
latencies whatever the replay's own concurrency is, so a replay can check the analysis path but
can never stand in for a new measurement.

Usage:  python3 bench/replay_server.py data/cpu-03/raw.jsonl --port 18081
"""
from __future__ import annotations

import argparse
import bisect
import itertools
import json
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import metrics_scrape  # sibling module: bench/ is on sys.path when run as a script

PREFIX_DEFAULT = "paged_engine:"


class Recording:
    def __init__(self, path: pathlib.Path, prefix: str = PREFIX_DEFAULT) -> None:
        self.prefix = prefix
        self.requests: list[dict] = []
        metrics: list[dict] = []
        with path.open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                kind = rec.get("record_type")
                if kind == "request":
                    self.requests.append(rec)
                elif kind == "metrics" and "values" in rec:
                    metrics.append(rec)
        if not self.requests:
            raise ValueError(f"{path}: no request records to replay")
        self.requests.sort(key=lambda r: (r["t_start"], r["idx"]))
        metrics.sort(key=lambda r: r["t"])
        t_first = metrics[0]["t"] if metrics else 0.0
        self.metric_offsets = [m["t"] - t_first for m in metrics]
        self.metric_values = [m["values"] for m in metrics]
        self._next = itertools.cycle(range(len(self.requests)))
        self._lock = threading.Lock()

    def next_request(self) -> dict:
        with self._lock:
            return self.requests[next(self._next)]

    def metrics_text(self, elapsed: float) -> str:
        if not self.metric_values:
            return ""
        i = max(0, bisect.bisect_right(self.metric_offsets, elapsed) - 1)
        values = self.metric_values[i]
        lines = []
        for short, full in metrics_scrape.PINNED.items():
            if short in values:
                lines.append(f'{self.prefix}{full}{{model_name="replay"}} {values[short]}')
        return "\n".join(lines) + "\n"


def make_handler(rec: Recording, started: float):
    class Handler(BaseHTTPRequestHandler):
        server_version = "replay/0.1"

        def log_message(self, fmt, *args):  # quiet: the driver's output is the record
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # stdlib naming
            if self.path in ("/healthz", "/readyz"):
                self._send(200, b"ok\n", "text/plain")
            elif self.path == "/metrics":
                text = rec.metrics_text(time.monotonic() - started)
                self._send(200, text.encode(), "text/plain; version=0.0.4")
            else:
                self._send(404, b'{"error": "not found"}', "application/json")

        def do_POST(self):
            if self.path != "/v1/completions":
                return self._send(404, b'{"error": "not found"}', "application/json")
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            t_arrive = time.monotonic()
            r = rec.next_request()
            if r.get("error"):
                msg = json.dumps({"error": {"message": f"replayed: {r['error']}"}}).encode()
                return self._send(503, msg, "application/json")
            times = r["token_times_s"]
            if not body.get("stream"):
                time.sleep(max(0.0, t_arrive + r["e2e_s"] - time.monotonic()))
                out = {"object": "text_completion",
                       "choices": [{"index": 0, "text": "", "finish_reason": r["finish_reason"]}],
                       "usage": {"prompt_tokens": r["prompt_tokens"],
                                 "completion_tokens": r["completion_tokens"],
                                 "total_tokens": r["prompt_tokens"] + r["completion_tokens"]}}
                return self._send(200, json.dumps(out).encode(), "application/json")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i, t in enumerate(times):
                time.sleep(max(0.0, t_arrive + t - time.monotonic()))
                last = i == len(times) - 1
                chunk = {"object": "text_completion",
                         "choices": [{"index": 0, "text": "",
                                      "finish_reason": r["finish_reason"] if last else None}]}
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    return Handler


def build_server(path: pathlib.Path, host: str = "127.0.0.1", port: int = 0,
                 prefix: str = PREFIX_DEFAULT) -> ThreadingHTTPServer:
    rec = Recording(path, prefix)
    server = ThreadingHTTPServer((host, port), make_handler(rec, time.monotonic()))
    server.daemon_threads = True
    return server


def main() -> int:
    ap = argparse.ArgumentParser(description="replay a bench/driver.py recording over HTTP")
    ap.add_argument("recording", type=pathlib.Path)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18081)
    ap.add_argument("--prefix", default=PREFIX_DEFAULT)
    args = ap.parse_args()
    server = build_server(args.recording, args.host, args.port, args.prefix)
    print(f"replay_server: serving {args.recording} on http://{args.host}:{server.server_port}",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

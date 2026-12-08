"""The bench harness: metrics parsing, replay fidelity, and the CPU lane's provenance header.

Replay fidelity is the property that lets the analysis path be re-run in CI against recordings:
the driver, pointed at bench/replay_server.py, must observe the timings that were recorded. Sleep
guarantees a lower bound, so the assertion is "never early, and not late by more than a generous
scheduling margin" — strict enough to catch a replay that ignores the timings, loose enough not
to flake on a busy CI runner.

Stdlib only; no cluster, no engine, no network beyond 127.0.0.1.
"""

import importlib
import importlib.util
import json
import pathlib
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
# The bench modules import each other by name, as they do when run as scripts from bench/.
sys.path.insert(0, str(ROOT / "bench"))
cpu_lane = importlib.import_module("cpu_lane")
driver = importlib.import_module("driver")
metrics_scrape = importlib.import_module("metrics_scrape")
replay_server = importlib.import_module("replay_server")
REQUIRED_FIELDS = importlib.import_module("test_provenance").REQUIRED_FIELDS


def load_module(rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


analyse = load_module("scripts/analyse.py")

# Shape copied from the paged-attention-engine README's /metrics example (bucket lines omitted).
ENGINE_METRICS = """\
# HELP paged_engine:num_requests_running Number of requests in the running batch.
# TYPE paged_engine:num_requests_running gauge
paged_engine:num_requests_running{model_name="openai-community/gpt2"} 3
paged_engine:num_requests_waiting{model_name="openai-community/gpt2"} 5
paged_engine:kv_cache_usage_perc{model_name="openai-community/gpt2"} 0.96875
paged_engine:num_kv_blocks{model_name="openai-community/gpt2"} 64
paged_engine:num_preemptions_total{model_name="openai-community/gpt2"} 7
paged_engine:request_success_total{model_name="openai-community/gpt2",finished_reason="length"} 2
paged_engine:time_to_first_token_seconds_sum{model_name="openai-community/gpt2"} 0.18892764100007753
"""


class TestMetricsScrape(unittest.TestCase):
    def test_parse_and_reduce_to_pinned_series(self):
        samples = metrics_scrape.parse(ENGINE_METRICS)
        self.assertIn(("paged_engine:num_kv_blocks", {"model_name": "openai-community/gpt2"}, 64.0),
                      samples)
        values = metrics_scrape.reduce(samples, "paged_engine:")
        self.assertEqual(values, {"running": 3.0, "waiting": 5.0, "kv_usage": 0.96875,
                                  "num_kv_blocks": 64.0, "preemptions_total": 7.0})

    def test_absent_series_is_absent_not_zero(self):
        values = metrics_scrape.reduce(metrics_scrape.parse(ENGINE_METRICS), "vllm:")
        self.assertEqual(values, {})

    def test_malformed_line_is_an_error(self):
        with self.assertRaises(ValueError):
            metrics_scrape.parse("paged_engine:num_requests_running{oops\n")


def recording(path: pathlib.Path, ttft: float, gap: float, tokens: int) -> list[float]:
    times = [round(ttft + k * gap, 6) for k in range(tokens)]
    recs = [{"record_type": "provenance", "experiment": "replay-fixture"}]
    for i in range(4):
        recs.append({"record_type": "request", "concurrency": 1, "idx": i, "worker": 0,
                     "t_start": float(i), "token_times_s": times, "e2e_s": times[-1],
                     "completion_tokens": tokens, "prompt_tokens": 4, "max_tokens": tokens,
                     "finish_reason": "length", "error": None})
    recs.append({"record_type": "metrics", "t": 0.0, "concurrency": 1,
                 "values": {"running": 1.0, "waiting": 0.0, "kv_usage": 0.25}})
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return times


class TestReplayFidelity(unittest.TestCase):
    def test_driver_sees_the_recorded_timings(self):
        ttft, gap, tokens = 0.08, 0.03, 5
        with tempfile.TemporaryDirectory() as d:
            rec_path = pathlib.Path(d) / "recorded.jsonl"
            times = recording(rec_path, ttft, gap, tokens)
            server = replay_server.build_server(rec_path)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                self.assertEqual(metrics_scrape.snapshot(url),
                                 {"running": 1.0, "waiting": 0.0, "kv_usage": 0.25})
                out = pathlib.Path(d) / "replayed.jsonl"
                failures = driver.run_sweep(url, [1, 2], 2, 4, tokens, out,
                                            {"experiment": "replay"}, metrics_interval=0.05)
            finally:
                server.shutdown()
                server.server_close()
            self.assertEqual(failures, 0)
            replayed = [json.loads(line) for line in out.read_text().splitlines()]
            reqs = [r for r in replayed if r["record_type"] == "request"]
            self.assertEqual(len(reqs), 2 + 4)  # max(2, 2*c) requests per level
            for r in reqs:
                self.assertEqual(r["completion_tokens"], tokens)
                self.assertEqual(r["finish_reason"], "length")
                for got, want in zip(r["token_times_s"], times):
                    self.assertGreaterEqual(got, want, "replay sent a token early")
                    self.assertLess(got, want + 0.25, "replay sent a token far too late")
            summary = analyse.summarise(out)  # the replay goes through the same analysis path
            self.assertEqual(summary["completion_tokens_per_request"], tokens)
            self.assertGreaterEqual(summary["levels"]["c1"]["ttft_p50_s"], ttft)


class TestCpuLaneProvenance(unittest.TestCase):
    def header(self, **overrides):
        kw = {"timestamp_utc": "2026-12-08T00:00:00Z", "git_sha": "abc1234",
              "command": "make exp-cpu-02", "engine_ref": "249df30", "k8s_version": "v1.31.0",
              "kind_version": "v0.33.0", "model_name": "openai-community/gpt2",
              "model_revision": "607a30d", "host": "test host", "vm": "4 CPU / 5.8 GiB", "extra": {}}
        kw.update(overrides)
        return cpu_lane.build_provenance(**kw)

    def test_header_satisfies_test_provenance(self):
        header = self.header()
        missing = [f for f in REQUIRED_FIELDS if not str(header.get(f, "")).strip()]
        self.assertEqual(missing, [])
        self.assertEqual(header["gpu_model"], "none (CPU lane)")
        self.assertIn("249df30", header["vllm_version"])

    def test_unknown_engine_commit_is_refused(self):
        with self.assertRaises(SystemExit):
            self.header(engine_ref="")

    def test_cpu_quantity_and_cgroup_stat(self):
        self.assertEqual(cpu_lane.parse_cpu_quantity("3"), 3.0)
        self.assertEqual(cpu_lane.parse_cpu_quantity("2500m"), 2.5)
        stat = cpu_lane.parse_cpu_stat("usage_usec 1500\nuser_usec 1000\nnr_throttled 2\n")
        self.assertEqual(stat["usage_usec"], 1500)
        with self.assertRaises(ValueError):
            cpu_lane.parse_cpu_stat("usage 12\n")  # cgroup v1 shape


if __name__ == "__main__":
    unittest.main()

"""Analysis maths, and proof that every committed summary.json is what analyse.py makes of its raw file.

scripts/analyse.py is the only place a percentile is computed, so it is the one place a wrong
percentile could hide. The last test closes the other gap: a summary.json edited by hand (or left
stale after the raw data changed) no longer matches a fresh analysis of the raw file and fails here.

Stdlib only.
"""

import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_module(rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


analyse = load_module("scripts/analyse.py")


def synthetic_raw(path: pathlib.Path, levels=(1, 2), tokens=4, gap=0.01, ttft=0.05) -> None:
    """A tiny but complete driver recording: provenance, levels, requests, metrics."""
    recs = [{"record_type": "provenance", "experiment": "synthetic", "cpu_limit_cores": 2}]
    t = 0.0
    usage = 0
    for c in levels:
        recs.append({"record_type": "level_start", "concurrency": c, "requests": 2 * c, "t": t,
                     "metrics": {"preemptions_total": 0}, "cpu_usage_usec": usage})
        for i in range(2 * c):
            times = [round(ttft + k * gap, 6) for k in range(tokens)]
            recs.append({"record_type": "request", "concurrency": c, "idx": i, "worker": i % c,
                         "t_start": t, "token_times_s": times, "e2e_s": times[-1] + 0.001,
                         "completion_tokens": tokens, "prompt_tokens": 8, "max_tokens": tokens,
                         "finish_reason": "length", "error": None})
            recs.append({"record_type": "metrics", "t": t, "concurrency": c,
                         "values": {"running": c, "waiting": 0, "kv_usage": 0.1 * c}})
        t += 1.0
        usage += 1_000_000 * c  # c CPU-seconds in a one-second level
        recs.append({"record_type": "level_end", "concurrency": c, "t": t,
                     "metrics": {"preemptions_total": c - 1}, "cpu_usage_usec": usage})
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))


class TestPercentile(unittest.TestCase):
    def test_linear_interpolation(self):
        xs = [4.0, 1.0, 3.0, 2.0]  # unsorted on purpose
        self.assertEqual(analyse.percentile(xs, 0), 1.0)
        self.assertEqual(analyse.percentile(xs, 100), 4.0)
        self.assertAlmostEqual(analyse.percentile(xs, 50), 2.5)
        self.assertAlmostEqual(analyse.percentile(xs, 90), 3.7)

    def test_single_value(self):
        self.assertEqual(analyse.percentile([7.0], 99), 7.0)

    def test_empty_is_an_error_not_a_zero(self):
        with self.assertRaises(ValueError):
            analyse.percentile([], 50)


class TestPearson(unittest.TestCase):
    def test_perfect_positive_and_negative(self):
        self.assertAlmostEqual(analyse.pearson([1, 2, 3], [2, 4, 6]), 1.0)
        self.assertAlmostEqual(analyse.pearson([1, 2, 3], [6, 4, 2]), -1.0)

    def test_undefined_is_none_not_zero(self):
        self.assertIsNone(analyse.pearson([1, 1, 1], [1, 2, 3]))  # constant x
        self.assertIsNone(analyse.pearson([1, 2], [1, 2]))        # too few points


class TestKnee(unittest.TestCase):
    def test_first_step_that_buys_too_little(self):
        pts = [(1, 10.0), (2, 19.0), (4, 30.0), (8, 32.0), (16, 31.0)]
        self.assertEqual(analyse.knee(pts, 0.10), 4)

    def test_never_reached(self):
        self.assertIsNone(analyse.knee([(1, 10.0), (2, 20.0), (4, 40.0)], 0.10))


class TestConstantOutput(unittest.TestCase):
    def test_varying_output_length_fails_loudly(self):
        with self.assertRaises(SystemExit):
            analyse.assert_constant_output([{"completion_tokens": 32}, {"completion_tokens": 31}])


class TestSummarise(unittest.TestCase):
    def test_synthetic_recording(self):
        with tempfile.TemporaryDirectory() as d:
            raw = pathlib.Path(d) / "raw.jsonl"
            synthetic_raw(raw)
            s = analyse.summarise(raw, correlate=True)
        self.assertEqual(s["completion_tokens_per_request"], 4)
        c1, c2 = s["levels"]["c1"], s["levels"]["c2"]
        self.assertEqual(c1["tokens_per_s"], 8.0)    # 2 requests x 4 tokens in 1 s
        self.assertEqual(c2["tokens_per_s"], 16.0)
        self.assertEqual(c1["ttft_p50_s"], 0.05)
        self.assertEqual(c1["itl_p50_s"], 0.01)
        self.assertEqual(c2["preemptions"], 1)
        self.assertEqual(c1["cpu_util"], 0.5)        # 1 CPU-second / 1 s / 2-core limit
        self.assertEqual(s["saturation_onset_concurrency"], 2)
        self.assertIsNone(s["knee_concurrency"])
        self.assertEqual(s["correlation_with_e2e_p95"]["n_levels"], 2)

    def test_failed_request_stops_the_analysis(self):
        with tempfile.TemporaryDirectory() as d:
            raw = pathlib.Path(d) / "raw.jsonl"
            synthetic_raw(raw)
            lines = raw.read_text().splitlines()
            i = next(n for n, line in enumerate(lines) if '"request"' in line)
            rec = json.loads(lines[i])
            rec["error"] = "HTTP 503"
            lines[i] = json.dumps(rec)
            raw.write_text("\n".join(lines) + "\n")
            with self.assertRaises(SystemExit):
                analyse.summarise(raw)


class TestCommittedSummariesReproduce(unittest.TestCase):
    def test_every_summary_matches_a_fresh_analysis_of_its_raw_file(self):
        summaries = sorted((ROOT / "data").rglob("summary.json"))
        if not summaries:
            self.skipTest("no results committed yet")
        for path in summaries:
            with self.subTest(summary=str(path.relative_to(ROOT))):
                stored = json.loads(path.read_text())
                params = stored["analysis"]
                fresh = analyse.summarise(path.parent / stored["source"], params["correlate"],
                                          params["knee_threshold"])
                self.assertEqual(stored, json.loads(json.dumps(fresh)),
                                 "summary.json differs from analyse.py's output for its raw file")


if __name__ == "__main__":
    unittest.main()

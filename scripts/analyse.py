#!/usr/bin/env python3
"""The only place in this repository where a percentile or a correlation is ever computed.

Centralised on purpose: one implementation, unit-tested in tests/test_analyse.py, used by both
the live run and the replay. A percentile computed inline in three places is three chances to
be quietly wrong.

NOT YET IMPLEMENTED — write this yourself in week 13. Specifically:
  - percentiles p50/p90/p99 over per-request TTFT and inter-token latency
  - --correlate : Pearson r(CPU util, p95 latency) vs r(KV-cache util, p95) vs r(queue depth, p95)
  - knee detection over the concurrency sweep
  - an assertion that output token count per request is CONSTANT across the sweep, because
    tokens/sec is trivially inflated by generating fewer tokens
"""
raise SystemExit("analyse.py: not implemented")

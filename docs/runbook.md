# GPU session runbook

Rented GPU time is the one resource here that cannot be recovered. This file exists so that no
billed minute is ever spent reading documentation or debugging shell.

**Precondition, enforced by the Makefile:** `make dry-run` passes. Every GPU script has already
run end to end against a CPU stub.

## Before `make gpu-up`

- [ ] Billing alarm and hard spend cap confirmed active on the AWS account
- [ ] `tofu plan` reviewed and understood
- [ ] The experiment to be run is decided in advance and written here
- [ ] A wall-clock budget is set for the session, and a stop time

## During

- [ ] Record the billed hourly rate into `data/PROVENANCE.md` at first launch, from the invoice
- [ ] Capture `kubectl describe node` output to `data/` rather than describing it in prose
- [ ] Read vLLM's `/metrics` endpoint on day one and pin the metric names verbatim into
      `bench/metrics_scrape.py` alongside the vLLM version. No metric name is written from memory.

## After — non-negotiable

- [ ] `make gpu-down`
- [ ] `tofu plan` returns empty
- [ ] Results committed the same day, with provenance headers

_Minute-by-minute session plans to be written in week 14, after `make dry-run` is green._

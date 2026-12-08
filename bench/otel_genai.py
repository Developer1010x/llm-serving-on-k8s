#!/usr/bin/env python3
"""otel_genai — NOT YET IMPLEMENTED.

Intended to emit OpenTelemetry GenAI semantic-convention spans for each request (see
docs/notes/04-otel-genai-semconv.md). Deliberately left out of the CPU lane implemented in
Dec 2026 (docs/guide-cpu-lane.md): neither CPU-lane experiment needs tracing, the attribute names
have not yet been checked against the current semantic-conventions release, and a span exporter
would add a dependency to a harness that is stdlib-only. Implement it when a question needs it.
"""
raise SystemExit("otel_genai: not implemented")

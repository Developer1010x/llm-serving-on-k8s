#!/usr/bin/env python3
"""Regenerate every numeral in README.md and FINDINGS.md from files under data/.

CI runs this then `git diff --exit-code`, so a hand-typed figure cannot survive a push.

NOT YET IMPLEMENTED. Until data/ contains results this is a no-op that exits 0, so the
week-1 repository is honestly green rather than falsely green.

Design, to implement in week 13:
  - Prose carries placeholders of the form <!--num:gpu-03.ttft_p95-->123.4<!--/num-->
  - This script loads data/<experiment>/summary.json, resolves each key, rewrites the span
  - Any placeholder with no backing key is a hard error, not a silent skip
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

def main() -> int:
    results = [p for p in (ROOT / "data").rglob("summary.json")]
    if not results:
        print("make_numbers: no results under data/ yet — nothing to regenerate")
        return 0
    print("make_numbers: NOT IMPLEMENTED, but data/ now has results — implement before claiming", file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())

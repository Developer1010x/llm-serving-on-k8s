#!/usr/bin/env python3
"""Regenerate every numeral in README.md and FINDINGS.md from files under data/.

CI runs this then `git diff --exit-code`, so a hand-typed figure cannot survive a push.

Implemented in Dec 2026 as part of the CPU lane; walkthrough in docs/guide-cpu-lane.md.
  - Prose carries placeholders of the form <!--num:gpu-03.ttft_p95-->123.4<!--/num-->
  - This script loads data/<experiment>/summary.json, resolves each key, rewrites the span
  - Any placeholder with no backing key is a hard error, not a silent skip

Keys are dotted paths into summary.json: `cpu-03.levels.c8.tokens_per_s` reads
data/cpu-03/summary.json -> ["levels"]["c8"]["tokens_per_s"]. Values are written exactly as
scripts/analyse.py stored them (it does the rounding); null is written as "n/a".
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROSE = ["README.md", "FINDINGS.md"]
SPAN = re.compile(r"<!--num:(?P<exp>[a-z0-9-]+)\.(?P<key>[A-Za-z0-9_.]+)-->(?P<old>.*?)<!--/num-->")


class MissingKey(KeyError):
    pass


def render(value) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MissingKey(f"value {value!r} is not a number")
    return str(value)


def resolve(data: pathlib.Path, exp: str, key: str, cache: dict) -> str:
    if exp not in cache:
        path = data / exp / "summary.json"
        if not path.is_file():
            raise MissingKey(f"no {path.relative_to(data.parent)} for experiment {exp!r}")
        cache[exp] = json.loads(path.read_text())
    node = cache[exp]
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            raise MissingKey(f"{exp}.{key}: no {part!r} in data/{exp}/summary.json")
        node = node[part]
    return render(node)


def rewrite(text: str, data: pathlib.Path, cache: dict) -> str:
    def sub(m: re.Match) -> str:
        value = resolve(data, m.group("exp"), m.group("key"), cache)
        return f"<!--num:{m.group('exp')}.{m.group('key')}-->{value}<!--/num-->"

    return SPAN.sub(sub, text)


def main(root: pathlib.Path = ROOT) -> int:
    cache: dict = {}
    for name in PROSE:
        path = root / name
        if not path.is_file():
            continue
        old = path.read_text()
        try:
            new = rewrite(old, root / "data", cache)
        except MissingKey as e:
            print(f"make_numbers: {name}: {e.args[0]}", file=sys.stderr)
            return 1
        if new != old:
            path.write_text(new)
        print(f"make_numbers: {name}: {len(SPAN.findall(new))} figures, "
              f"{'rewritten' if new != old else 'unchanged'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""scripts/make_numbers.py: placeholders resolve from data/, unknown keys are hard errors, and the
committed prose already equals what the generator would write.

The last test is the local twin of .github/workflows/numbers.yml (`make numbers` then
`git diff --exit-code`): it fails `make check` before a push rather than after.

Stdlib only.
"""

import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_numbers", ROOT / "scripts" / "make_numbers.py")
make_numbers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_numbers)


class TestMakeNumbers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "data" / "cpu-03").mkdir(parents=True)
        (self.root / "data" / "cpu-03" / "summary.json").write_text(json.dumps(
            {"knee_concurrency": 8, "levels": {"c8": {"tokens_per_s": 41.5}}, "none_key": None}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_rewrites_stale_values_and_is_idempotent(self):
        readme = self.root / "README.md"
        readme.write_text("knee <!--num:cpu-03.knee_concurrency-->999<!--/num--> at "
                          "<!--num:cpu-03.levels.c8.tokens_per_s-->0<!--/num--> tok/s, "
                          "<!--num:cpu-03.none_key-->x<!--/num-->\n")
        self.assertEqual(make_numbers.main(self.root), 0)
        first = readme.read_text()
        self.assertIn("-->8<!--", first)
        self.assertIn("-->41.5<!--", first)
        self.assertIn("-->n/a<!--", first)
        self.assertEqual(make_numbers.main(self.root), 0)
        self.assertEqual(readme.read_text(), first)

    def test_unknown_key_is_a_hard_error(self):
        (self.root / "README.md").write_text("<!--num:cpu-03.no_such_key-->1<!--/num-->\n")
        self.assertEqual(make_numbers.main(self.root), 1)

    def test_unknown_experiment_is_a_hard_error(self):
        (self.root / "README.md").write_text("<!--num:gpu-03.ttft_p95-->1<!--/num-->\n")
        self.assertEqual(make_numbers.main(self.root), 1)

    def test_committed_prose_is_already_regenerated(self):
        cache = {}
        for name in make_numbers.PROSE:
            text = (ROOT / name).read_text()
            with self.subTest(file=name):
                self.assertEqual(make_numbers.rewrite(text, ROOT / "data", cache), text,
                                 f"{name} has a figure that `make numbers` would change")


if __name__ == "__main__":
    unittest.main()

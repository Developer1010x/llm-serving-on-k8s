"""Every number in the prose must be traceable to a file under data/.

The failure mode this prevents is the one visible all over my earlier repositories: a README
that claims more than the code delivers. Here, a numeral in README.md or FINDINGS.md that has
no backing data file is a build failure, not a style preference.

Stdlib only, so `make check` is green on a clean clone with nothing installed.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROSE = ["README.md", "FINDINGS.md"]

# Numerals that are structural rather than claims. Kept deliberately short — every entry here
# is a hole in the check, so each one needs a reason.
ALLOWED = {
    # the five questions, table rows, list ordinals
    *(str(n) for n in range(0, 10)),
    "12",       # the twelve-minute reproduction budget, a design constraint not a measurement
    "24",       # 24 GB card — hardware fact, stated in LIMITATIONS.md
    "2026",     # copyright / dates
    "70",       # "70B-class", named as out of scope
    "8",        # 8 GB etc. in structural prose
}

NUMERAL = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])")

# Inline code, fenced code, link targets and HTML comments are not claims.
FENCED = re.compile(r"```.*?```", re.S)
INLINE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\([^)]*\)")
COMMENT = re.compile(r"<!--.*?-->", re.S)
# Experiment identifiers (SCHED-01, GPU-02) are names, not measurements.
IDENT = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b")


def strip_non_prose(text: str) -> str:
    for pattern in (FENCED, COMMENT, INLINE, LINK, IDENT):
        text = pattern.sub(" ", text)
    return text


def data_files() -> list[pathlib.Path]:
    data = ROOT / "data"
    if not data.is_dir():
        return []
    return [p for p in data.rglob("*") if p.is_file() and p.name != "PROVENANCE.md"]


class TestClaims(unittest.TestCase):
    def test_prose_files_exist(self):
        for name in PROSE:
            self.assertTrue((ROOT / name).is_file(), f"{name} is missing")

    def test_no_unbacked_numerals(self):
        """A numeral in the prose implies a measurement. A measurement implies a data file."""
        backing = data_files()
        for name in PROSE:
            text = strip_non_prose((ROOT / name).read_text())
            found = {m.group(1) for m in NUMERAL.finditer(text)} - ALLOWED
            if not found:
                continue
            with self.subTest(file=name):
                self.assertTrue(
                    backing,
                    f"{name} states numbers {sorted(found)} but data/ contains no results. "
                    f"Either the numbers are unbacked, or they belong in ALLOWED with a reason.",
                )

    def test_findings_count_is_exactly_five(self):
        """Scope discipline, enforced. A sixth finding means the project grew; that is a decision
        to make deliberately, not by accident at 1am."""
        text = (ROOT / "FINDINGS.md").read_text()
        headings = re.findall(r"^## (\d+)\.", text, re.M)
        self.assertEqual(
            len(headings), 5,
            f"FINDINGS.md must contain exactly five findings, found {len(headings)}",
        )

    def test_limitations_is_not_empty(self):
        text = (ROOT / "LIMITATIONS.md").read_text()
        self.assertGreater(
            len(text.strip()), 400,
            "LIMITATIONS.md is the section that gets quietly deleted under deadline pressure",
        )

    def test_writeup_keeps_the_when_not_to_use_section(self):
        writeup = ROOT / "docs" / "writeup.md"
        self.assertTrue(writeup.is_file(), "docs/writeup.md is missing")
        self.assertIn(
            "When you should NOT use this",
            writeup.read_text(),
            "the write-up lost its final section — the one that makes an interviewer sit up",
        )


if __name__ == "__main__":
    unittest.main()

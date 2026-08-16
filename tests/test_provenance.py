"""Every results file records the exact conditions that produced it.

A benchmark number without provenance is an anecdote. Six months from now, in an interview, the
question is not "what was your throughput" — it is "on what, running what, at what version." This
test makes the answer impossible to lose.

Stdlib only.
"""

import json
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def git(*args: str) -> str | None:
    """Run a git command in the repo root. Returns None if git or the repo is unavailable."""
    try:
        out = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
        )
    except (OSError, FileNotFoundError):
        return None
    return out.stdout if out.returncode == 0 else None


def tracked_files() -> list[str]:
    out = git("ls-files")
    return [line for line in (out or "").splitlines() if line]

REQUIRED_FIELDS = [
    "timestamp_utc",      # when
    "git_sha",            # which commit of this repo produced it
    "command",            # the exact command line, so it can be re-run
    "instance_type",      # what it ran on ("laptop-kind" is a valid answer)
    "gpu_model",          # or "none" for the CPU-only experiments
    "driver_version",     # or "none"
    "cuda_version",       # or "none"
    "vllm_version",       # or "none"
    "k8s_version",        # kind or k3s, pinned
    "model_name",         # or "none"
    "model_revision",     # a tag is not enough; models get re-uploaded
]


def result_files() -> list[pathlib.Path]:
    if not DATA.is_dir():
        return []
    # .txt included so captured golden files (verbatim API-server output) cannot slip the check.
    return [
        p for p in DATA.rglob("*")
        if p.is_file()
        and p.suffix in {".json", ".jsonl", ".csv", ".txt"}
        and not p.name.endswith(".provenance.json")
    ]


def read_header(path: pathlib.Path) -> dict | None:
    """Provenance is the first JSON object of a .jsonl, or a sibling .provenance.json."""
    sidecar = path.with_suffix(path.suffix + ".provenance.json")
    if sidecar.is_file():
        try:
            return json.loads(sidecar.read_text())
        except json.JSONDecodeError:
            return None
    if path.suffix == ".jsonl":
        with path.open() as fh:
            first = fh.readline().strip()
        if not first:
            return None
        try:
            obj = json.loads(first)
        except json.JSONDecodeError:
            return None
        return obj if obj.get("record_type") == "provenance" else None
    return None


class TestProvenance(unittest.TestCase):
    def test_provenance_schema_is_documented(self):
        self.assertTrue(
            (DATA / "PROVENANCE.md").is_file(),
            "data/PROVENANCE.md documents the header schema and the recorded billed rate",
        )

    def test_every_result_file_carries_a_complete_header(self):
        files = result_files()
        if not files:
            self.skipTest("no results committed yet")
        for path in files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                header = read_header(path)
                self.assertIsNotNone(
                    header,
                    "no provenance header — expected a leading "
                    '{"record_type": "provenance", ...} line, or a .provenance.json sidecar',
                )
                missing = [f for f in REQUIRED_FIELDS if not str(header.get(f, "")).strip()]
                self.assertEqual(missing, [], f"provenance fields missing or empty: {missing}")

    def test_no_model_weights_or_binaries_committed(self):
        """458 MB of checked-in .pt files is a lesson learned elsewhere. Not repeating it.

        Checks what git TRACKS, not what happens to be on disk — a gitignored .pyc is not a
        problem, a committed one is.
        """
        bad_suffixes = {".pt", ".pth", ".bin", ".safetensors", ".gguf", ".onnx", ".pyc", ".pyo"}
        offenders = [
            f for f in tracked_files()
            if pathlib.PurePosixPath(f).suffix in bad_suffixes
        ]
        self.assertEqual(offenders, [], "binaries do not belong in git")

    def test_no_terraform_state_or_secrets_committed(self):
        offenders = [
            f for f in tracked_files()
            if ".tfstate" in f or f.endswith((".pem", ".key")) or f.endswith(".env")
        ]
        self.assertEqual(
            offenders, [], "OpenTofu state and secrets can leak credentials and are gitignored"
        )

    def test_single_author_identity(self):
        """Seven git identities across a portfolio is how 'did you write this?' gets answered no.

        One identity in this repo, from the first commit.
        """
        out = git("log", "--format=%an <%ae>")
        if out is None:
            self.skipTest("no commits yet, or not a git repository")
        identities = {line.strip() for line in out.splitlines() if line.strip()}
        if not identities:
            self.skipTest("no commits yet")
        self.assertEqual(
            len(identities), 1,
            f"expected exactly one author identity, found {sorted(identities)}",
        )


if __name__ == "__main__":
    unittest.main()

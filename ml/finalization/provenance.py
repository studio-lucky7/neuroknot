"""Portable run provenance and verification of the original Windows artifacts."""

import re
import subprocess
from hashlib import sha256
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
ML = SOURCE.parent
ROOT = ML.parent
FORMAT = "sha256-lf-v1"
SOURCE_FILES = (
    "finalization/EVALUATION_PROTOCOL.md", "finalization/world.py", "finalization/models.py",
    "finalization/benchmark.py", "finalization/run_benchmark.py", "finalization/provenance.py",
    "neuroknot_ml/__init__.py", "neuroknot_ml/elo.py", "neuroknot_ml/evaluate.py",
    "neuroknot_ml/selection.py", "neuroknot_ml/skills.py",
)
LEGACY_FILES = {
    "world.py", "models.py", "benchmark.py", "run_benchmark.py", "EVALUATION_PROTOCOL.md",
}


def lf(data):
    return data.replace(b"\r\n", b"\n")


def digest(path):
    return sha256(lf(path.read_bytes())).hexdigest()


def check_legacy(files):
    """Reconstruct the measured 0f5257f checkout endings from retained Git blobs."""
    if files.keys() != LEGACY_FILES:
        raise ValueError("unexpected legacy source inventory")
    for name, expected in files.items():
        raw = lf((SOURCE / "artifacts" / "review-legacy-source" / name).read_bytes())
        original = raw.replace(b"\n", b"\r\n") if name == "benchmark.py" else raw[:-1] + b"\r\n"
        if not raw.endswith(b"\n") or sha256(original).hexdigest() != expected:
            raise ValueError(f"legacy SHA-256 mismatch: {name}")


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def source_revision(asserted=None):
    if asserted is not None and not re.fullmatch(r"[0-9a-f]{40}", asserted):
        raise ValueError("--source-commit requires a full lowercase Git SHA")
    try:
        checkout = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
    except (OSError, subprocess.CalledProcessError):
        checkout = None
    if checkout != ROOT:
        if asserted is None:
            raise ValueError("a Git archive requires --source-commit with its originating full SHA")
        return {"commit": asserted, "origin": "archive-asserted"}
    head = git("rev-parse", "HEAD").decode("ascii").strip()
    if asserted is not None and asserted != head:
        raise ValueError("--source-commit does not match this checkout's HEAD")
    for name in SOURCE_FILES:
        blob = git("show", f"HEAD:ml/{name}")
        if lf(blob) != lf((ML / name).read_bytes()):
            raise ValueError(f"commit benchmark source changes before running: {name}")
    return {"commit": head, "origin": "git-verified"}


def source_hashes():
    return {name: digest(ML / name) for name in SOURCE_FILES}


def run_artifacts(split):
    artifacts = [f"{split}_{suffix}.csv" for suffix in ("seeds", "paired")]
    artifacts.extend((f"{split}_decision.json", "candidates.json"))
    if split == "test":
        artifacts.extend(("test_reliability.csv", "validate_decision.json"))
    return artifacts


def check_current(manifest, out, split):
    if manifest["hash_format"] != FORMAT:
        raise ValueError("unsupported benchmark hash format")
    if manifest["files"] != source_hashes():
        raise ValueError(f"{split}: source inventory or SHA-256 mismatch")
    actual = {name: digest(out / name) for name in run_artifacts(split)}
    if manifest["artifacts"] != actual:
        raise ValueError(f"{split}: artifact inventory or SHA-256 mismatch")

"""Bump pyproject.toml, src/rcommander/__init__.py, and optionally uv.lock."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def bump_files(root: Path, version: str) -> None:
    """Update version strings in pyproject.toml and src/rcommander/__init__.py under root."""
    if not SEMVER_RE.match(version):
        raise ValueError(f"version {version!r} must match X.Y.Z")

    pyproject = root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    new_text, count = re.subn(
        r'(?m)^(version\s*=\s*")[^"]+(")',
        rf"\g<1>{version}\g<2>",
        text,
        count=1,
    )
    if count != 1:
        raise ValueError(f"failed to update version in {pyproject}")
    pyproject.write_bytes(new_text.encode("utf-8"))

    init_py = root / "src" / "rcommander" / "__init__.py"
    init_text = init_py.read_text(encoding="utf-8")
    new_init, init_count = re.subn(
        r'(?m)^(__version__\s*=\s*")[^"]+(")',
        rf"\g<1>{version}\g<2>",
        init_text,
        count=1,
    )
    if init_count != 1:
        raise ValueError(f"failed to update __version__ in {init_py}")
    init_py.write_bytes(new_init.encode("utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("version", help="Numeric X.Y.Z version")
    ap.add_argument("--lock", action="store_true", help="Also run 'uv lock'")
    args = ap.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    bump_files(root, args.version)
    if args.lock:
        subprocess.run(["uv", "lock"], cwd=root, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

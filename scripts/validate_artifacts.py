"""Verify checksums of files listed in an artifact manifest."""

import argparse
import hashlib
import json
from pathlib import Path


def validate(manifest: Path) -> None:
    """Raise ValueError on a missing, out-of-directory or mismatched artifact."""
    root = manifest.resolve().parent
    files = json.loads(manifest.read_text())["files"]
    if not files:
        raise ValueError("No files in manifest")
    for name, metadata in files.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Invalid artifact path: {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != metadata["sha256"]:
            raise ValueError(f"Checksum mismatch: {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    validate(parser.parse_args().manifest)

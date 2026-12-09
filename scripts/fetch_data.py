"""Download the UCI Bank Marketing archive and rebuild data/bank_marketing.csv from it.

For a fresh clone on a machine whose Silo is empty: `dvc pull` has nothing to pull
there, but the data is public. This script fetches the official archive, checks
that the source file is byte-for-byte the one this project was built from
(sha256), and runs scripts/convert_source.py. The result has the same md5 as the
committed DVC pointer, so DVC treats it as the tracked version.

Usage:
  uv run python scripts/fetch_data.py                    # download from UCI
  uv run python scripts/fetch_data.py --zip bankmarketing.zip   # use an archive you already have
"""
from __future__ import annotations

import argparse
import hashlib
import io
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from convert_source import main as convert  # noqa: E402

URL = "https://archive.ics.uci.edu/static/public/222/bank+marketing.zip"
MEMBER = "bank-additional/bank-additional-full.csv"
# The sha256 of the source file this project was built from (see docs/DATA_DICTIONARY.md).
SOURCE_SHA256 = "74adfc578bf77a7ff4bb1ba4a9f8709d9e3c6907342959c2c8416847e0afb4d8"


def read_source(archive: bytes) -> bytes:
    """The CSV, from the outer archive or from the bank-additional.zip nested inside it."""
    with zipfile.ZipFile(io.BytesIO(archive)) as outer:
        names = outer.namelist()
        if MEMBER in names:
            return outer.read(MEMBER)
        nested = next((n for n in names if n.endswith("bank-additional.zip")), None)
        if nested is None:
            raise SystemExit(f"neither {MEMBER} nor bank-additional.zip is in the archive: {names}")
        with zipfile.ZipFile(io.BytesIO(outer.read(nested))) as inner:
            return inner.read(MEMBER)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zip", type=Path, help="a local copy of the UCI archive")
    args = parser.parse_args()

    if args.zip:
        archive = args.zip.read_bytes()
    else:
        print(f"downloading {URL}")
        with urllib.request.urlopen(URL, timeout=60) as response:
            archive = response.read()

    source = read_source(archive)
    digest = hashlib.sha256(source).hexdigest()
    if digest != SOURCE_SHA256:
        raise SystemExit(f"unexpected source file: sha256 {digest}, expected {SOURCE_SHA256}")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bank-additional-full.csv"
        path.write_bytes(source)
        convert(path, None)


if __name__ == "__main__":
    main()

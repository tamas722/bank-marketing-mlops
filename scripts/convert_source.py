from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd

OUTPUT = Path(__file__).resolve().parents[1] / "data" / "bank_marketing.csv"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(source: Path) -> None:
    frame = pd.read_csv(source, sep=";")
    frame.columns = [c.replace(".", "_") for c in frame.columns]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(OUTPUT, index=False)
    print(f"source  {source.name}  sha256={sha256(source)}")
    print(f"output  {OUTPUT.name}  sha256={sha256(OUTPUT)}  rows={len(frame)}  cols={frame.shape[1]}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))

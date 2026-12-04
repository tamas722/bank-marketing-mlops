from __future__ import annotations
 
import argparse
import hashlib
from pathlib import Path
 
import pandas as pd
 
OUTPUT = Path(__file__).resolve().parents[1] / "data" / "bank_marketing.csv"
 
 
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
 
 
def main(source: Path, first_rows: int | None) -> None:
    frame = pd.read_csv(source, sep=";")
    if first_rows is not None:
        frame = frame.head(first_rows)
    frame.columns = [c.replace(".", "_") for c in frame.columns]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(OUTPUT, index=False)
    print(f"source  {source.name}  sha256={sha256(source)}")
    print(f"output  {OUTPUT.name}  sha256={sha256(OUTPUT)}  rows={len(frame)}  cols={frame.shape[1]}")
 
 
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert the UCI Bank Marketing file.")
    parser.add_argument("source", type=Path, help="path to bank-additional-full.csv")
    parser.add_argument("--first-rows", type=int, default=None, help="keep only the first N rows")
    args = parser.parse_args()
    main(args.source, args.first_rows)
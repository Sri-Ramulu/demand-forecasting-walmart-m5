"""Seed Walmart M5's source system: Kaggle's five files as documents in MongoDB.

    python platform/mongodb_seed.py           run once from the project folder; safe to run again

It reads Kaggle's files from data/raw and fills the database m5 of the cluster named in platform/.env:

    calendar          one document per day                  the 14 fields as delivered
    sales             one document per item and store       its codes, and units for the days that sold
    prices            one document per item and store       its weeks and their prices
    extract_control   one document per file                 rows, MD5 and header, so each extract can be proved

The validation file and the answer template are not stored: they are the same items and stores over fewer days, and
zeros. The notebook writes all five files back from these documents, byte for byte.
"""
from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterable, Iterator
from itertools import batched, groupby
from pathlib import Path

FILES = ("calendar.csv", "sell_prices.csv", "sales_train_evaluation.csv", "sales_train_validation.csv",
         "sample_submission.csv")                                       # Kaggle's five, in the order they are extracted


def calendar_documents(lines: Iterable[str]) -> Iterator[dict]:
    """calendar.csv, header first → one document per day, every field as text."""
    lines = iter(lines)
    names = next(lines).rstrip("\n").split(",")
    for number, line in enumerate(lines, 1):
        yield {"_id": number, **dict(zip(names, line.rstrip("\n").split(",")))}


def sales_documents(lines: Iterable[str]) -> Iterator[dict]:
    """sales_train_evaluation.csv, header first → one document per item and store. Two days in three sold nothing,
    so only the days with units are kept: {"<day number>": units}."""
    lines = iter(lines)
    next(lines)
    for number, line in enumerate(lines, 1):
        _, item, department, category, store, state, *days = line.rstrip("\n").split(",")
        yield {"_id": number, "item_id": item, "dept_id": department, "cat_id": category, "store_id": store,
               "state_id": state, "units": {str(day): int(units) for day, units in enumerate(days, 1) if units != "0"}}


def price_documents(lines: Iterable[str]) -> Iterator[dict]:
    """sell_prices.csv, header first → one document per item and store: its weeks and their prices, side by side."""
    lines = iter(lines)
    next(lines)
    rows = (line.rstrip("\n").split(",") for line in lines)
    for number, ((store, item), weekly) in enumerate(groupby(rows, key=lambda row: (row[0], row[1])), 1):
        weeks, prices = zip(*((int(week), float(price)) for _, _, week, price in weekly))
        yield {"_id": number, "store_id": store, "item_id": item, "weeks": list(weeks), "prices": list(prices),
               "rows": len(weeks)}


COLLECTIONS: dict[str, tuple[str, Callable[[Iterable[str]], Iterator[dict]]]] = {
    # Collection   Kaggle file it is made from       How
    "calendar":    ("calendar.csv",                  calendar_documents),
    "sales":       ("sales_train_evaluation.csv",    sales_documents),
    "prices":      ("sell_prices.csv",               price_documents),
}


def control(raw: Path) -> list[dict]:
    """One control document per file: its rows, its MD5 and its header line, as Kaggle delivered them."""
    recorded = []
    for position, file in enumerate(FILES, 1):
        with (raw / file).open("rb") as delivered:
            header = delivered.readline()
            digest, rows = hashlib.md5(header), 0                       # A file fingerprint, not a secret
            while piece := delivered.read(1 << 20):
                digest.update(piece)
                rows += piece.count(b"\n")
        recorded.append({"_id": position, "file": file, "rows": rows, "md5": digest.hexdigest(),
                         "header": header.decode("utf-8").rstrip("\n")})
    return recorded


def seed(database, raw: Path, batch: int = 500) -> dict[str, int]:
    """Fill the database from Kaggle's files and return the documents written per collection. A database whose
    control already describes these files is left alone. The control is written last, so a seed that was cut
    short is done again from the start."""
    recorded = control(raw)
    if list(database["extract_control"].find(sort=[("_id", 1)])) == recorded:
        return {}
    for name in (*COLLECTIONS, "extract_control"):
        database[name].drop()
    written = {}
    for name, (file, build) in COLLECTIONS.items():
        written[name] = 0
        with (raw / file).open(encoding="utf-8") as lines:
            for documents in batched(build(lines), batch):              # The free cluster takes 100 operations a second
                database[name].insert_many(list(documents))
                written[name] += len(documents)
    database["extract_control"].insert_many(recorded)
    return written


def main() -> None:
    root = Path(__file__).resolve().parents[1]                          # The project folder, so `src` resolves
    sys.path.insert(0, str(root))
    from src.stack import Mongo, settings_in

    raw = root / "data" / "raw"
    missing = [file for file in FILES if not (raw / file).exists()]
    if missing:
        raise SystemExit(f"data/raw lacks {', '.join(missing)}. Download the M5 files from Kaggle first (README.md).")
    source = Mongo(settings_in(root / "platform" / ".env"))
    try:
        written = seed(source.database, raw)
    finally:
        source.close()
    print("MongoDB already holds these files" if not written else
          "Seeded " + " · ".join(f"{name} {documents:,}" for name, documents in written.items()) + " documents")


if __name__ == "__main__":
    main()

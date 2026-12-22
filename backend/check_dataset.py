"""Read-only integrity checks for the supplied Twiggy Genie v1 files."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

DEFAULT = Path(__file__).resolve().parents[1] / "1797832421911-twiggy_genie_v1" / "twiggy_genie_v1"


def read_rows(folder, name, expected_ids):
    path = folder / ("dishes.json" if name == "dish" else f"{name}s.json")
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{path.name} must contain a list of records")
    if Counter(row.get("id") for row in rows) != Counter(expected_ids):
        raise ValueError(f"Invalid {name} IDs in {path.name} (missing, duplicate or unexpected)")
    return rows


def compare_csv(path, records):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != list(records[0]):
            raise ValueError(f"{path.name} columns differ from JSON")
        for record in records:
            expected = {
                key: ";".join(value) if key == "allergens" else str(value)
                for key, value in record.items()
            }
            if next(reader, None) != expected:
                raise ValueError(f"{path.name} differs from JSON at {record['id']}")
        if next(reader, None) is not None:
            raise ValueError(f"Extra records in {path.name}")


def check_dataset(folder):
    restaurants = read_rows(folder, "restaurant", (f"R{i:03}" for i in range(1, 121)))
    dishes = read_rows(folder, "dish", (f"D{i:04}" for i in range(1, 3001)))
    intents = read_rows(folder, "intent", range(1, 41))
    ids = {row["id"] for row in restaurants}
    counts = Counter(row["restaurant_id"] for row in dishes)
    for key in counts:
        if key not in ids:
            raise ValueError(f"Unknown restaurant {key}")
    for key in sorted(ids):
        if counts[key] != 25:
            raise ValueError(f"Expected 25 dishes for {key}, found {counts[key]}")
    compare_csv(folder / "restaurants.csv", restaurants)
    compare_csv(folder / "dishes.csv", dishes)
    return f"Verified {len(restaurants)} restaurants, {len(dishes)} dishes and {len(intents)} intent IDs"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, default=DEFAULT)
    try:
        print(check_dataset(parser.parse_args().folder))
    except (OSError, ValueError, TypeError, KeyError, csv.Error) as error:
        print(f"Dataset check failed: {error}", file=sys.stderr)
        sys.exit(1)

"""Load the golden dataset from data/eval_items.json into the eval_items table.

Usage:
    python load_data.py                      # loads data/eval_items.json
    python load_data.py data/other_set.json  # loads a different file

Safe to re-run: new item_ids are added, existing ones are updated, nothing is duplicated.
"""
import json
import sys
from collections import Counter
from pathlib import Path

from db import get_eval_items, upsert_eval_items

REQUIRED_FIELDS = ("item_id", "category", "prompt")


def load_items(path):
    with open(path, encoding="utf-8") as f:
        items = json.load(f)

    # Validate before touching the database
    errors = []
    seen = set()
    for n, item in enumerate(items, start=1):
        missing = [k for k in REQUIRED_FIELDS if not item.get(k)]
        if missing:
            errors.append(f"item #{n}: missing {missing}")
        item_id = item.get("item_id")
        if item_id in seen:
            errors.append(f"item #{n}: duplicate item_id '{item_id}'")
        seen.add(item_id)

    if errors:
        print("Found problems in", path)
        for e in errors:
            print("  -", e)
        sys.exit(1)

    return items


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/eval_items.json")
    items = load_items(path)

    count = upsert_eval_items(items)
    print(f"Loaded {count} items from {path}")

    # Show what's now in the database
    in_db = get_eval_items()
    by_category = Counter(i["category"] for i in in_db)
    print(f"eval_items table now has {len(in_db)} items:")
    for category, n in sorted(by_category.items()):
        print(f"  {category:<12} {n}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Describe only public source records, using each locale's registered field bindings."""
import argparse
from collections import Counter
from importlib.resources import files
from pathlib import Path
import json
import re
from statistics import median

from medsynth import REGISTRY, load_locale
from medsynth.schemas import all_index_configs

ROOT = Path(__file__).resolve().parents[1]


def summarize(directory, locale):
    rows = []
    words = []
    aliases = {name: Counter() for name in ("patient_id", "age", "date", "conditions", "smoking", "free_text")}
    ids = Counter()
    ages = 0
    for name, facility, _ in all_index_configs(locale):
        path = directory / f"{name}.ndjson"
        if not path.is_file():
            continue
        fields = locale.field_names[facility]
        lengths = []
        with path.open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                doc = json.loads(line)
                for concept, seen in aliases.items():
                    key = fields.get(concept)
                    if key in doc:
                        seen[key] += 1
                ids[type(doc.get(fields["patient_id"])).__name__] += 1
                if re.fullmatch(r"\s*\d+\s*[-–—]\s*\d+\s*", str(doc.get(fields["age"]))):
                    ages += 1
                note = doc.get(fields["free_text"]) or ""
                lengths.append(0 if note == "[free text generation skipped]" else len(note.split()))
        rows.append((name, len(lengths), sum(0 < n <= 15 for n in lengths)))
        words.extend(n for n in lengths if n)
    if not rows:
        raise ValueError(f"No registered {locale.code} sources in {directory}")
    return {"rows": rows, "aliases": aliases, "id_types": ids, "age_ranges": ages, "notes": len(words),
            "median": median(words) if words else None, "short": sum(n <= 15 for n in words)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--locale", choices=REGISTRY, default="ar_SA")
    parser.add_argument("--data-dir", type=Path, help="Directory containing a single locale's public NDJSON")
    args = parser.parse_args()
    directory = args.data_dir or ROOT / "sample_data" / (args.locale if args.locale != "he_IL" else "")
    if args.data_dir is None and not directory.is_dir():
        directory = files("medsynth").joinpath("sample_data", args.locale)
    try:
        stats = summarize(directory, load_locale(args.locale))
    except ValueError as exc:
        parser.error(str(exc))
    total = sum(row[1] for row in stats["rows"])
    print(f"# {args.locale} corpus\n\n{total} records across {len(stats['rows'])} indices.")
    print(f"{stats['short']} of {stats['notes']} nonempty notes contain at most 15 words "
          f"(median {stats['median'] if stats['notes'] else 'n/a'}, whitespace split).")
    print(f"{stats['age_ranges']} records have age ranges. ID types are {dict(stats['id_types'])}.")
    print("\n| Source | Records | Short notes |\n|---|---:|---:|")
    for name, count, short in stats["rows"]:
        print(f"| `{name}` | {count} | {short} |")
    print("\n| Concept | Observed fields |\n|---|---|")
    for concept, seen in stats["aliases"].items():
        values = ", ".join(f"`{name}` ({n})" for name, n in seen.most_common())
        print(f"| `{concept}` | {values} |")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generate index templates from the registered MedSynth locale schemas."""

import argparse
import json
import os
from pathlib import Path

from medsynth.locales import REGISTRY, load_locale
from medsynth.schemas import all_index_configs

DEFAULT_LOCALE = "ar_SA"


def registered_sources(locale_code):
    locale = load_locale(locale_code)
    return {
        index: (locale.field_names[facility].get("free_text"), mapping)
        for index, facility, mapping in all_index_configs(locale)
    }


def vector_mapping(dimensions):
    return {
        "type": "dense_vector",
        "dims": dimensions,
        "index": True,
        "similarity": "cosine",
    }


def index_template(index, mapping, dimensions=None):
    mappings = mapping["mappings"]
    properties = mappings["properties"]
    if dimensions is not None:
        properties = {**properties, "text_embedding": vector_mapping(dimensions)}
    return {
        "index_patterns": [index],
        "template": {
            "settings": {"number_of_shards": 1, "number_of_replicas": 0},
            "mappings": {**mappings, "properties": properties},
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--locale", choices=REGISTRY, default=os.getenv("MEDSYNTH_LOCALE") or DEFAULT_LOCALE)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--embed-dims", type=int, default=os.getenv("EMBED_DIMS") or "1024")
    parser.add_argument("--no-embed", action="store_true", help="Omit the dense-vector field")
    args = parser.parse_args()
    if args.locale not in REGISTRY:
        parser.error("--locale must be a registered MedSynth locale.")
    if not 1 <= args.embed_dims <= 4096:
        parser.error("--embed-dims must be in the range 1 through 4096.")
    output_dir = args.output_dir or Path(__file__).with_name("index_templates") / args.locale
    output_dir.mkdir(parents=True, exist_ok=True)
    dimensions = None if args.no_embed else args.embed_dims
    for index, (_, mapping) in registered_sources(args.locale).items():
        destination = output_dir / f"{index}.json"
        with destination.open("w", encoding="utf-8") as stream:
            json.dump(index_template(index, mapping, dimensions), stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    print(f"Generated {args.locale} templates in {output_dir}.")


if __name__ == "__main__":
    main()

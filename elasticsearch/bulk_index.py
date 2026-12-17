#!/usr/bin/env python3
"""Load registered MedSynth NDJSON sources into Elasticsearch."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
import json
import math
import os
from pathlib import Path
import re
import sys

from dotenv import load_dotenv
from elasticsearch import ApiError, Elasticsearch, helpers
from elastic_transport import TransportError

from generate_templates import DEFAULT_LOCALE, index_template, registered_sources, vector_mapping

ROOT = Path(__file__).resolve().parents[1]
BATCH_SIZE = 64


class SourceError(RuntimeError):
    pass


@dataclass
class Source:
    name: str
    text_field: str | None
    template: dict
    documents: list[tuple[str, dict]]
    metadata: dict


@dataclass(frozen=True)
class Embedding:
    id: str
    dimensions: int
    model: str | None = None


def source_directory(locale, data_dir=None):
    if data_dir is not None:
        return data_dir
    path = ROOT / "sample_data" / locale
    if path.is_dir():
        return path
    if locale == "he_IL" and (ROOT / "sample_data").is_dir():
        return ROOT / "sample_data"
    return files("medsynth").joinpath("sample_data", locale)


def read_sources(locale, data_dir=None, templates_dir=None):
    registry = registered_sources(locale)
    directory = source_directory(locale, data_dir)
    if not directory.is_dir():
        raise SourceError(f"The {locale} data directory is missing. Stage sample data or set --data-dir.")
    sources = {}
    for name, (text_field, mapping) in sorted(registry.items()):
        path = directory.joinpath(f"{name}.ndjson")
        if not path.is_file():
            continue

        raw = path.read_bytes()
        documents = []
        for line_number, line in enumerate(raw.decode("utf-8").split("\n"), start=1):
            if not line.strip():
                continue
            try:
                document = json.loads(line)
            except ValueError:
                raise SourceError(f"Invalid JSON at {name}.ndjson line {line_number}.") from None
            if not isinstance(document, dict):
                raise SourceError(f"Expected a document at {name}.ndjson line {line_number}.")
            document.pop("text_embedding", None)
            documents.append((str(line_number), document))
        if not documents:
            continue

        template = index_template(name, mapping)
        if templates_dir is not None:
            path = templates_dir / f"{name}.json"
            if not path.is_file():
                raise SourceError(f"Missing {name}.json in --templates-dir.")
            template = json.loads(path.read_text(encoding="utf-8"))
            if template.get("index_patterns") != [name]:
                raise SourceError(f"The template for {name} must target that exact index.")
            properties = template["template"]["mappings"]["properties"]
            if text_field and properties.get(text_field, {}).get("type") != "text":
                raise SourceError(f"The template for {name} must map its registered clinical text field.")
        meta = {"locale": locale, "sha256": sha256(raw).hexdigest(), "document_ids": "ndjson-line-v1"}
        sources[name] = Source(name, text_field, template, documents, meta)

    if not sources:
        raise SourceError(f"The data directory has no nonempty registered MedSynth sources for {locale}.")
    return sources


def embed_batch(es, embedding, index, texts):
    try:
        result = es.inference.text_embedding(
            inference_id=embedding.id, input=texts, timeout="120s",
        )
        vectors = [item["embedding"] for item in result["text_embedding"]]
    except (ApiError, TransportError, KeyError, TypeError):
        raise SourceError(f"Embedding failed for {index} via {embedding.id}. Check endpoint reachability and model settings.") from None

    if len(vectors) != len(texts) or any(
        not isinstance(vector, list)
        or len(vector) != embedding.dimensions
        or not all(isinstance(item, (int, float)) and math.isfinite(item) for item in vector)
        or not any(vector)
        for vector in vectors
    ):
        raise SourceError(f"Expected {embedding.dimensions}-dimensional nonzero embeddings for every input to {embedding.id}.")
    return vectors


def embed_documents(es, sources, embedding):
    for source in sources.values():
        if not source.text_field:
            continue
        documents = [
            (document, text)
            for _, document in source.documents
            if isinstance(text := document.get(source.text_field), str) and text.strip()
        ]
        print(f"Embedding {len(documents)} documents for {source.name}.", flush=True)
        for start in range(0, len(documents), BATCH_SIZE):
            batch = documents[start:start + BATCH_SIZE]
            vectors = embed_batch(es, embedding, source.name, [text for _, text in batch])
            for (document, _), vector in zip(batch, vectors, strict=True):
                document["text_embedding"] = vector


def load_sources(es_url, auth, sources, *, embedding=None, replace_source=False):
    with Elasticsearch(es_url, basic_auth=auth, request_timeout=125) as es:
        try:
            if isinstance(embedding, Embedding) and embedding.model is None:
                endpoint = es.inference.get(task_type="text_embedding", inference_id=embedding.id)["endpoints"][0]
                settings = endpoint["service_settings"]
                if settings.get("dimensions", embedding.dimensions) != embedding.dimensions:
                    raise SourceError(f"Embedding endpoint {embedding.id} produces different dimensions. Match --embed-dims to its setup.")
                embedding = Embedding(embedding.id, embedding.dimensions, settings.get("model_id"))
            return index_sources(es, sources, embedding=embedding, replace_source=replace_source)
        except (ApiError, TransportError) as exc:
            status = getattr(exc, "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise SourceError(f"Elasticsearch source loading failed ({detail}).") from None


def index_sources(es, sources, *, embedding=None, replace_source=False):
    """Prepare mappings and embeddings before changing source indices."""
    existing = {}
    desired = {}
    pending = {}
    counts = {}
    for source in sources.values():
        # Get mappings for the exact name. An alias or data stream resolves to a different key.
        reply = es.options(ignore_status=404).indices.get_mapping(index=source.name)
        if reply.meta.status != 404:
            if list(reply) != [source.name]:
                raise SourceError(f"Source name {source.name} resolves to an alias or data stream.")
            existing[source.name] = reply[source.name]["mappings"]

        spec = source.template["template"]
        mappings = spec["mappings"]
        properties = dict(mappings["properties"])
        properties.pop("text_embedding", None)
        embed_source = embedding is not None and source.text_field is not None
        if embed_source:
            properties["text_embedding"] = vector_mapping(embedding.dimensions)
        embedding_settings = {
            "inference_id": embedding.id, "model": embedding.model, "dimensions": embedding.dimensions,
        } if embed_source else None
        current = existing.get(source.name)
        current_meta = current.get("_meta", {}) if current is not None else {}
        stored = current_meta.get("medsynth_source", {})
        metadata = {**source.metadata, "complete": False, "embedding": embedding_settings}
        desired[source.name] = {
            **mappings,
            "properties": properties,
            "_meta": {**mappings.get("_meta", {}), **current_meta, "medsynth_source": metadata},
        }
        if current is not None and not replace_source and any(
            stored.get(key) != value for key, value in source.metadata.items()
        ):
            raise SourceError(
                f"Index {source.name} contains different or unmanaged data. Use --replace-source to replace "
                "the registered source indices represented in this run."
            )
        current_vector = current.get("properties", {}).get("text_embedding") if current else None
        desired_vector = properties.get("text_embedding")
        if not replace_source and desired_vector is not None and current_vector is not None and any(
            current_vector.get(key) != value for key, value in desired_vector.items()
        ):
            raise SourceError(f"Index {source.name} has an incompatible vector mapping. Use --replace-source to rebuild it.")
        if (
            not replace_source and stored.get("complete") and (not embed_source or stored.get("embedding") == embedding_settings)
            and es.count(index=source.name)["count"] == len(source.documents)
        ):
            counts[source.name] = len(source.documents)
            print(f"Reused {counts[source.name]} documents in {source.name}.")
        else:
            pending[source.name] = source

    if embedding is not None:
        embed_documents(es, pending, embedding)

    for source in pending.values():
        current = existing.get(source.name)
        if current is not None and replace_source:
            es.indices.delete(index=source.name)
            current = None
        mapping = desired[source.name]
        if current is None:
            es.indices.create(index=source.name, mappings=mapping, settings=source.template["template"]["settings"])
        else:
            properties = {}
            if "text_embedding" in mapping["properties"] and "text_embedding" not in current.get("properties", {}):
                properties["text_embedding"] = mapping["properties"]["text_embedding"]
            es.indices.put_mapping(index=source.name, meta=mapping["_meta"], properties=properties)

        if embedding is None and current is not None:
            actions = (
                {"_op_type": "update", "_index": source.name, "_id": doc_id, "doc": document, "doc_as_upsert": True}
                for doc_id, document in source.documents
            )
        else:
            actions = (
                {"_index": source.name, "_id": doc_id, "_source": document}
                for doc_id, document in source.documents
            )
        successful = 0
        failures = 0
        for ok, _ in helpers.streaming_bulk(es, actions, raise_on_error=False, refresh="wait_for"):
            successful += int(ok)
            failures += int(not ok)
        if failures:
            raise SourceError(f"Index {source.name} reported {failures} failed writes. Re-run setup after checking the mapping.")
        completed_meta = {
            **mapping["_meta"],
            "medsynth_source": {**mapping["_meta"]["medsynth_source"], "complete": True},
        }
        es.indices.put_mapping(index=source.name, meta=completed_meta)
        counts[source.name] = successful
        print(f"Indexed {successful} documents in {source.name}.")
    return counts


def main():
    load_dotenv(ROOT / ".env", override=False)
    sys.path.insert(0, str(ROOT))
    from agent.setup import load_stack_endpoints

    load_stack_endpoints()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--es-url", default=os.getenv("ES_URL") or f"http://localhost:{os.getenv('ES_PORT', '9200')}")
    parser.add_argument("--es-user", default=os.getenv("ES_USER", "elastic"))
    parser.add_argument("--locale", default=os.getenv("MEDSYNTH_LOCALE") or DEFAULT_LOCALE)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--templates-dir", type=Path)
    parser.add_argument("--replace-source", action="store_true", help="Replace only registered source indices represented by input files")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--embed", action="store_true", help="Use the registered Elasticsearch embedding inference endpoint")
    mode.add_argument("--no-embed", action="store_true", help="Index structured fields and text only (default)")
    parser.add_argument(
        "--embedding-inference-id", default=os.getenv("EMBED_INFERENCE_ID") or (
            "e5_embedder" if os.getenv("INFERENCE_MODE") == "cloud" else "cohort-embed-local"
        ),
    )
    parser.add_argument("--embed-dims", type=int, default=os.getenv("EMBED_DIMS") or "1024")
    args = parser.parse_args()
    if not 1 <= args.embed_dims <= 4096:
        parser.error("--embed-dims must be in the range 1 through 4096.")
    if args.embed and not re.fullmatch(r"[a-z][a-z0-9_-]{0,99}", args.embedding_inference_id):
        parser.error("--embedding-inference-id must start with a lowercase letter and use lowercase letters, digits, '_' or '-'.")
    password = os.getenv("ELASTIC_PASSWORD")
    if not password:
        raise SourceError("Set ELASTIC_PASSWORD in the environment or .env.")
    sources = read_sources(args.locale, args.data_dir, args.templates_dir)
    embedding = Embedding(args.embedding_inference_id, args.embed_dims) if args.embed else None
    counts = load_sources(
        args.es_url, (args.es_user, password), sources, embedding=embedding, replace_source=args.replace_source,
    )
    print(f"Loaded {sum(counts.values())} documents from {len(counts)} source indices.")


if __name__ == "__main__":
    try:
        main()
    except SourceError as exc:
        print(f"Load failed. {exc}", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Load failed while reading configuration or sources ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)

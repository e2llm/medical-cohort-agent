import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("medsynth")


@pytest.fixture
def loader(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "elasticsearch"))
    import bulk_index
    return bulk_index


class MappingResponse(dict):
    def __init__(self, value, status=200):
        super().__init__(value)
        self.meta = SimpleNamespace(status=status)


def write_source(directory, name, documents):
    path = directory / f"{name}.ndjson"
    path.write_text("\n".join(
        json.dumps(document, ensure_ascii=False) if document is not None else ""
        for document in documents
    ) + "\n", encoding="utf-8")


def capture_bulk(monkeypatch, loader):
    indexed = {}

    def streaming_bulk(es, actions, **options):
        for action in actions:
            key = (action["_index"], action["_id"])
            if action.get("_op_type") == "update":
                indexed.setdefault(key, {}).update(action["doc"])
            else:
                indexed[key] = action["_source"].copy()
            yield True, {}

    monkeypatch.setattr(loader.helpers, "streaming_bulk", streaming_bulk)
    return indexed


def test_reads_registered_sources_with_ndjson_line_ids_and_ignores_truth(tmp_path, loader):
    name, (notes_field, _) = next(iter(loader.registered_sources("ar_SA").items()))
    write_source(tmp_path, name, [{notes_field: "نص\u2028طبي"}, None, {notes_field: "حالة"}])
    (tmp_path / "truth.ndjson").write_text("not an index source", encoding="utf-8")
    sources = loader.read_sources("ar_SA", tmp_path)
    assert list(sources) == [name]
    assert sources[name].text_field == notes_field
    assert sources[name].documents == [("1", {notes_field: "نص\u2028طبي"}), ("3", {notes_field: "حالة"})]


def test_strict_same_source_rerun_writes_same_ids_without_embedding(tmp_path, loader, monkeypatch):
    name, (notes_field, _) = next(iter(loader.registered_sources("es_MX").items()))
    write_source(tmp_path, name, [{notes_field: "observación", "text_embedding": [0.2, 0.2]}])
    sources = loader.read_sources("es_MX", tmp_path)
    indexed = capture_bulk(monkeypatch, loader)
    es = Mock()
    es.options.return_value.indices.get_mapping.return_value = MappingResponse({}, 404)
    assert loader.index_sources(es, sources) == {name: 1}
    current = {**es.indices.create.call_args.kwargs["mappings"], "_meta": es.indices.put_mapping.call_args.kwargs["meta"]}
    es.options.return_value.indices.get_mapping.return_value = MappingResponse({name: {"mappings": current}})
    es.count.return_value = {"count": 1}
    assert loader.index_sources(es, loader.read_sources("es_MX", tmp_path)) == {name: 1}
    assert indexed == {(name, "1"): {notes_field: "observación"}}
    esi = es.indices
    esi.create.assert_called_once()
    esi.delete.assert_not_called()
    es.inference.text_embedding.assert_not_called()


def test_embeddings_follow_registered_field_and_mapping_dimension(tmp_path, loader, monkeypatch):
    name, (notes_field, _) = next(iter(loader.registered_sources("ar_SA").items()))
    write_source(tmp_path, name, [{notes_field: "نص طبي"}, {notes_field: ""}])
    sources = loader.read_sources("ar_SA", tmp_path)
    es = Mock()
    es.options.return_value.indices.get_mapping.return_value = MappingResponse({}, 404)
    es.inference.text_embedding.return_value = {"text_embedding": [{"embedding": [0.2, 0.4]}]}
    indexed = capture_bulk(monkeypatch, loader)
    loader.index_sources(es, sources, embedding=loader.Embedding("embed-local", 2))
    es.inference.text_embedding.assert_called_once_with(
        inference_id="embed-local", input=["نص طبي"], timeout="120s",
    )
    mappings = es.indices.create.call_args.kwargs["mappings"]
    assert mappings["properties"]["text_embedding"]["dims"] == 2
    complete = es.indices.put_mapping.call_args.kwargs["meta"]
    assert complete["medsynth_source"]["embedding"]["inference_id"] == "embed-local"
    assert indexed[(name, "1")]["text_embedding"] == [0.2, 0.4]
    assert "text_embedding" not in indexed[(name, "2")]

    es.options.return_value.indices.get_mapping.return_value = MappingResponse({
        name: {"mappings": {**mappings, "_meta": complete}},
    })
    es.count.return_value = {"count": 2}
    assert loader.index_sources(es, loader.read_sources("ar_SA", tmp_path)) == {name: 2}
    assert loader.index_sources(
        es, loader.read_sources("ar_SA", tmp_path), embedding=loader.Embedding("embed-local", 2),
    ) == {name: 2}
    assert indexed[(name, "1")]["text_embedding"] == [0.2, 0.4]
    es.inference.text_embedding.assert_called_once()


def test_invalid_embeddings_fail_before_source_replacement(tmp_path, loader):
    name, (notes_field, _) = next(iter(loader.registered_sources("ar_SA").items()))
    write_source(tmp_path, name, [{notes_field: "نص طبي"}])
    sources = loader.read_sources("ar_SA", tmp_path)
    es = Mock()
    es.options.return_value.indices.get_mapping.return_value = MappingResponse({name: {"mappings": {}}})
    es.inference.text_embedding.return_value = {"text_embedding": [{"embedding": [0.2]}]}
    with pytest.raises(loader.SourceError, match="2-dimensional"):
        loader.index_sources(es, sources, embedding=loader.Embedding("embed-local", 2), replace_source=True)
    es.indices.delete.assert_not_called()
    es.indices.create.assert_not_called()


def test_source_replacement_rejects_alias_targets(tmp_path, loader):
    name, (notes_field, _) = next(iter(loader.registered_sources("ar_SA").items()))
    write_source(tmp_path, name, [{notes_field: "نص طبي"}])
    sources = loader.read_sources("ar_SA", tmp_path)
    es = Mock()
    es.options.return_value.indices.get_mapping.return_value = MappingResponse({"real-index": {"mappings": {}}})
    with pytest.raises(loader.SourceError, match="alias or data stream"):
        loader.index_sources(es, sources, replace_source=True)
    es.indices.delete.assert_not_called()

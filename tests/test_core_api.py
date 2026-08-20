import csv
import io
import json
import zipfile

import pytest

from tcpr.core_api import CoreError, CoreService, InMemoryKV


INDEX = {
    "primary_key": "id",
    "attributes": {
        "id": {"kind": "string"},
        "price": {"kind": "numeric", "units": {"": 1, "元": 1}},
        "color": {"kind": "enum"},
        "active": {"kind": "boolean"},
        "tags": {"kind": "multi"},
    },
}


def source(rows, filename="records.json"):
    return {"data": json.dumps(rows, ensure_ascii=False).encode(), "filename": filename}


def build_pair(rows):
    service = CoreService(InMemoryKV())
    index_id = service.build_index(INDEX)
    database_id = service.build_database(source(rows), index_id)
    return service, index_id, database_id


def test_build_index_uses_only_manual_definition(monkeypatch):
    import tcpr.core_api as core_api

    def fail_read(_file):
        raise AssertionError("build_index must not read a data file")

    monkeypatch.setattr(core_api, "_read_file", fail_read)
    service = CoreService(InMemoryKV())
    index_id = service.build_index(json.dumps(INDEX, ensure_ascii=False))
    payload = service.store.load("index", index_id)
    assert payload["primary_key"] == "id"
    assert payload["attributes"]["price"]["kind"] == "numeric"
    assert "postings" not in payload


@pytest.mark.parametrize(
    "definition",
    [
        "not-json",
        {"primary_key": "id"},
        {"primary_key": "id", "attributes": {}},
        {"primary_key": "missing", "attributes": {"id": {"kind": "string"}}},
        {"primary_key": "id", "attributes": {"id": {"kind": "numeric"}}},
        {"primary_key": 1, "attributes": {"id": {"kind": "string"}}},
        {"primary_key": "id", "attributes": {"ID": {"kind": "string"}, "id": {"kind": "string"}}},
        {"primary_key": "id", "attributes": {"id": {"kind": "unknown"}}},
        {"primary_key": "id", "attributes": {"id": {"kind": "string", "units": {"元": 1}}}},
        {"primary_key": "id", "attributes": {"id": {"kind": "numeric", "units": {"made-up": 1}}}},
    ],
)
def test_invalid_manual_index_definitions_are_rejected(definition):
    with pytest.raises(CoreError):
        CoreService(InMemoryKV()).build_index(definition)


def test_manual_types_units_missing_and_persisted_physical_index():
    service, index_id, database_id = build_pair([
        {"id": "a", "price": "10元", "color": "black", "active": "yes", "tags": ["usb", "metal"]},
        {"id": "b", "price": 20, "color": "white", "active": False},
    ])
    payload = service.store.load("database", database_id)
    assert payload["postings"] and payload["ranges"]["price"]
    result = service.search({"hard": [{"attr": "price", "op": "GE", "value": 15}]}, index_id, database_id)
    assert [item["id"] for item in result["results"]] == ["b"]
    assert result["results"][0]["attributes"]["tags"] == {"__tcpr_missing__": "multi"}
    assert service.search({"hard": [{"attr": "tags", "op": "EXISTS"}]}, index_id, database_id)["count"] == 1
    assert service.search({"hard": [{"attr": "active", "op": "EQ", "value": False}]}, index_id, database_id)["count"] == 1


def test_database_rejects_extra_or_missing_columns_without_activation():
    service, index_id, database_id = build_pair([
        {"id": "a", "price": 10, "color": "black", "active": True, "tags": ["usb"]},
    ])
    active_before = service.store.active("database")
    with pytest.raises(CoreError, match="attribute"):
        service.build_database(source([{"id": "a", "price": 10, "color": "black", "active": True, "tags": ["usb"], "extra": 1}]), index_id)
    assert service.store.active("database") == active_before
    with pytest.raises(CoreError, match="attributes"):
        service.build_database(source([{"id": "a", "price": 10, "color": "black", "active": True}]), index_id)
    assert service.store.active("database") == active_before
    assert service.search({"hard": [{"attr": "price", "op": "EQ", "value": 10}]}, index_id, database_id)["status"] == "OK"


def test_database_type_and_primary_key_failures_do_not_activate():
    service, index_id, _database_id = build_pair([
        {"id": "a", "price": 10, "color": "black", "active": True, "tags": ["usb"]},
    ])
    active_before = service.store.active("database")
    with pytest.raises(CoreError, match="normalize"):
        service.build_database(source([{"id": "a", "price": "not-a-number", "color": "black", "active": True, "tags": ["usb"]}]), index_id)
    assert service.store.active("database") == active_before
    with pytest.raises(CoreError, match="unique"):
        service.build_database(source([
            {"id": "a", "price": 10, "color": "black", "active": True, "tags": ["usb"]},
            {"id": "a", "price": 20, "color": "white", "active": False, "tags": ["metal"]},
        ]), index_id)
    assert service.store.active("database") == active_before


def test_csv_and_jsonl_ingest_use_the_manual_index():
    definition = {
        "primary_key": "code",
        "attributes": {
            "code": {"kind": "string"},
            "score": {"kind": "numeric"},
        },
    }
    rows = [{"code": "001", "score": "1.5"}, {"code": "002", "score": "2.5"}]
    service = CoreService(InMemoryKV())
    csv_stream = io.StringIO()
    writer = csv.DictWriter(csv_stream, fieldnames=["code", "score"])
    writer.writeheader()
    writer.writerows(rows)
    csv_source = {"data": csv_stream.getvalue().encode(), "filename": "rows.csv"}
    index_id = service.build_index(definition)
    database_id = service.build_database(csv_source, index_id)
    assert service.search({"hard": [{"attr": "score", "op": "RANGE", "value": 1, "value2": 2}]}, index_id, database_id)["count"] == 1

    jsonl = "\n".join(json.dumps(row) for row in rows).encode()
    jsonl_db = service.build_database({"data": jsonl, "filename": "rows.jsonl"}, index_id)
    assert service.search({"hard": [{"attr": "code", "op": "EQ", "value": "002"}]}, index_id, jsonl_db)["count"] == 1


def test_xlsx_ingest_and_deterministic_invalid_inputs():
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>id</t></is></c><c r="B1" t="inlineStr"><is><t>v</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>x</t></is></c><c r="B2"><v>3</v></c></row>'
        '</sheetData></worksheet>'
    ).encode()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    definition = {
        "primary_key": "id",
        "attributes": {"id": {"kind": "string"}, "v": {"kind": "numeric"}},
    }
    service = CoreService(InMemoryKV())
    index_id = service.build_index(definition)
    xlsx_db = service.build_database({"data": data.getvalue(), "filename": "records.xlsx"}, index_id)
    assert service.search({"hard": [{"attr": "v", "op": "EQ", "value": 3}]}, index_id, xlsx_db)["count"] == 1
    active_before = service.store.active("database")
    with pytest.raises(CoreError, match="unique"):
        service.build_database(source([{"id": "x", "v": 3}, {"id": "x", "v": 4}]), index_id)
    assert service.store.active("database") == active_before
    assert service.search({"hard": [{"attr": "v", "op": "EQ", "value": 3}]}, index_id, xlsx_db)["status"] == "OK"


def test_database_mismatch_and_search_hydrates_without_rebuilding(monkeypatch):
    service, index_id, database_id = build_pair([
        {"id": "a", "price": 10, "color": "black", "active": True, "tags": ["usb"]},
    ])
    other_index = service.build_index({"primary_key": "id", "attributes": {"id": {"kind": "string"}, "price": {"kind": "numeric"}, "color": {"kind": "enum"}, "active": {"kind": "boolean"}, "tags": {"kind": "multi"}}})
    result = service.search({"hard": [{"attr": "price", "op": "EQ", "value": 10}]}, other_index, database_id)
    assert result["status"] == "RESOURCE_MISMATCH"

    import tcpr.core_api as core_api
    original_init = core_api.InMemoryIndex.__init__

    def fail_init(self, products):
        raise AssertionError("search must hydrate the persisted index")

    monkeypatch.setattr(core_api.InMemoryIndex, "__init__", fail_init)
    try:
        result = service.search({"hard": [{"attr": "price", "op": "EQ", "value": 10}]}, index_id, database_id)
    finally:
        monkeypatch.setattr(core_api.InMemoryIndex, "__init__", original_init)
    assert result["status"] == "OK" and result["count"] == 1

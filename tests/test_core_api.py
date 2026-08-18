import csv
import io
import json
import zipfile
from xml.sax.saxutils import escape

import pytest

from tcpr.core_api import CoreError, CoreService, InMemoryKV


def source(rows, filename="records.json", primary_key=""):
    value = {"data": json.dumps(rows, ensure_ascii=False).encode(), "filename": filename}
    if primary_key:
        value["primary_key"] = primary_key
    return value


def build_pair(rows, filename="records.json", primary_key=""):
    service = CoreService(InMemoryKV())
    index_id = service.build_index(source(rows, filename, primary_key))
    database_id = service.build_database(source(rows, filename, primary_key), index_id)
    return service, index_id, database_id


def test_dynamic_json_missing_and_typed_query():
    service, index_id, database_id = build_pair([
        {"id": "a", "price": "10", "color": "black", "tags": ["usb", "metal"]},
        {"id": "b", "price": "20", "color": "white"},
    ])
    result = service.search({"hard": [{"attr": "price", "op": "GE", "value": 10}]}, index_id, database_id)
    assert [item["id"] for item in result["results"]] == ["a", "b"]
    result = service.search({"hard": [{"attr": "tags", "op": "CONTAINS", "value": "usb"}]}, index_id, database_id)
    assert [item["id"] for item in result["results"]] == ["a"]
    result = service.search({"hard": [{"attr": "color", "op": "EQ", "value": "black"}]}, index_id, database_id)
    assert result["status"] == "OK" and result["count"] == 1
    assert service.search({"hard": [{"attr": "tags", "op": "EXISTS"}]}, index_id, database_id)["count"] == 1


def test_csv_jsonl_and_configured_primary_key():
    rows = [{"code": "001", "score": "1.5"}, {"code": "002", "score": "2.5"}]
    service = CoreService(InMemoryKV())
    csv_stream = io.StringIO()
    writer = csv.DictWriter(csv_stream, fieldnames=["code", "score"])
    writer.writeheader()
    writer.writerows(rows)
    csv_source = {"data": csv_stream.getvalue().encode(), "filename": "rows.csv", "primary_key": "code"}
    index_id = service.build_index(csv_source)
    database_id = service.build_database(csv_source, index_id)
    assert service.search({"hard": [{"attr": "score", "op": "RANGE", "value": 1, "value2": 2}]}, index_id, database_id)["count"] == 1
    jsonl = "\n".join(json.dumps(row) for row in rows).encode()
    other_index = service.build_index({"data": jsonl, "filename": "rows.jsonl", "primary_key": "code"})
    assert other_index != index_id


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
    service, index_id, database_id = build_pair(
        [{"id": "x", "v": 3}], filename="records.json"
    )
    # XLSX is parsed by the same shared core; an index/database pair is valid.
    xlsx_index = service.build_index({"data": data.getvalue(), "filename": "records.xlsx"})
    xlsx_db = service.build_database({"data": data.getvalue(), "filename": "records.xlsx"}, xlsx_index)
    assert service.search({"hard": [{"attr": "v", "op": "EQ", "value": 3}]}, xlsx_index, xlsx_db)["count"] == 1
    with pytest.raises(CoreError, match="unique"):
        service.build_index(source([{"id": "x"}, {"id": "x"}]))
    assert service.search({"hard": [{"attr": "v", "op": "EQ", "value": 3}]}, index_id, database_id)["status"] == "OK"


def test_database_mismatch_and_unknown_attribute_are_stable_errors():
    service, index_id, database_id = build_pair([{"id": "a", "v": 1}])
    result = service.search({"hard": [{"attr": "unknown", "op": "EQ", "value": 1}]}, index_id, database_id)
    assert result["status"] == "INVALID_QUERY" and result["results"] == []
    other = service.build_index(source([{"id": "a", "v": 2}]))
    with pytest.raises(CoreError, match="match"):
        service.build_database(source([{"id": "a", "v": 1}]), other)

import json

import pytest

from tcpr import cli


def test_root_cli_exposes_only_three_operations(capsys):
    import tcpr

    parser = cli._parser()
    commands = set(parser._subparsers._group_actions[0].choices)
    assert commands == {"build-index", "build-database", "search"}
    assert set(tcpr.__all__) == {
        "CoreError", "CoreService", "InMemoryKV", "FileKV", "DirectoryKV",
        "build_index", "build_database", "search",
    }
    with pytest.raises(SystemExit) as error:
        parser.parse_args(["--help"])
    assert error.value.code == 0
    help_text = capsys.readouterr().out
    assert "build-index" in help_text
    assert "build-database" in help_text
    assert "search" in help_text
    assert "validate-schema" not in help_text
    assert "demo" not in help_text
    assert "--primary-key" not in help_text


def test_cli_three_processes_share_file_state_with_manual_index(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from types import SimpleNamespace

    rows = [{"id": "a", "color": "red", "price": 10}, {"id": "b", "color": "blue", "price": 20}]
    source_path = tmp_path / "records.json"
    source_path.write_text(json.dumps(rows), encoding="utf-8")
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps({
        "primary_key": "id",
        "attributes": {
            "id": {"kind": "string"},
            "color": {"kind": "enum"},
            "price": {"kind": "numeric", "units": {"": 1}},
        },
    }), encoding="utf-8")
    query_path = tmp_path / "query.json"
    query_path.write_text(json.dumps({"hard": [{"attr": "color", "op": "EQ", "value": "red"}]}), encoding="utf-8")
    state_dir = tmp_path / "state"
    env = dict(os.environ, PYTHONPATH=str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"), PYTHONDONTWRITEBYTECODE="1")

    def run(*args):
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "tcpr.cli", "--state-dir", str(state_dir), *map(str, args)],
            cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode:
            raise AssertionError(completed.stderr)
        return SimpleNamespace(stdout=completed.stdout)

    index_id = json.loads(run("build-index", index_path).stdout)["index_id"]
    database_id = json.loads(run("build-database", source_path, index_id).stdout)["database_id"]
    result = json.loads(run("search", query_path, index_id, database_id).stdout)
    assert result["status"] == "OK"
    assert [item["id"] for item in result["results"]] == ["a"]

    from tcpr.core_api import CoreError, CoreService, FileKV

    backend = FileKV(state_dir)
    service = CoreService(backend)
    active_before = service.store.active("index")
    with pytest.raises(CoreError):
        service.build_index({"primary_key": "id", "attributes": {"id": {"kind": "numeric"}}})
    assert service.store.active("index") == active_before
    backend.put("atomic:key", b"value")
    assert backend.get("atomic:key") == b"value"
    assert not list(state_dir.glob("*.tmp"))

    def fail_replace(_temporary, _destination):
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr(__import__("tcpr.core_api", fromlist=["os"]).os, "replace", fail_replace)
    with pytest.raises(OSError):
        backend.put("atomic:key", b"new-value")
    assert backend.get("atomic:key") == b"value"
    backend.delete("atomic:key")
    assert backend.get("atomic:key") is None

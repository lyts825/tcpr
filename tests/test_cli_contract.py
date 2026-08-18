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


def test_cli_three_processes_share_file_state_and_bad_input_preserves_current(tmp_path, monkeypatch):
    import json
    import os
    import subprocess
    import sys
    from types import SimpleNamespace

    rows = [{"id": "a", "color": "red", "price": 10}, {"id": "b", "color": "blue", "price": 20}]
    source_path = tmp_path / "records.json"
    source_path.write_text(json.dumps(rows), encoding="utf-8")
    query_path = tmp_path / "query.json"
    query_path.write_text(json.dumps({"hard": [{"attr": "color", "op": "EQ", "value": "red"}]}), encoding="utf-8")
    state_dir = tmp_path / "state"
    env = dict(os.environ, PYTHONPATH=str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"), PYTHONDONTWRITEBYTECODE="1")

    def run(*args):
        stdout_path = tmp_path / ("stdout-" + str(abs(hash(args))) + ".txt")
        stderr_path = tmp_path / ("stderr-" + str(abs(hash(args))) + ".txt")
        command = [sys.executable, "-B", "-m", "tcpr.cli", "--state-dir", str(state_dir), *map(str, args)]
        with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
            completed = subprocess.run(
                command,
                cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
                env=env,
                check=False,
                stdout=stdout,
                stderr=stderr,
                text=True,
            )
        if completed.returncode:
            raise AssertionError(stderr_path.read_text(encoding="utf-8"))
        return SimpleNamespace(stdout=stdout_path.read_text(encoding="utf-8"))

    index_id = json.loads(run("build-index", source_path).stdout)["index_id"]
    database_id = json.loads(run("build-database", source_path, index_id).stdout)["database_id"]
    result = json.loads(run("search", query_path, index_id, database_id).stdout)
    assert result["status"] == "OK"
    assert [item["id"] for item in result["results"]] == ["a"]

    from tcpr.core_api import CoreError, CoreService, FileKV

    backend = FileKV(state_dir)
    service = CoreService(backend)
    active_before = service.store.active("index")
    with pytest.raises(CoreError, match="unique"):
        service.build_index({"data": json.dumps([{"id": "x"}, {"id": "x"}]), "filename": "bad.json"})
    assert service.store.active("index") == active_before
    backend.put("atomic:key", b"value")
    assert backend.get("atomic:key") == b"value"
    assert not list(state_dir.glob("*.tmp"))
    import tcpr.core_api as core_api

    def fail_replace(_temporary, _destination):
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr(core_api.os, "replace", fail_replace)
    with pytest.raises(OSError):
        backend.put("atomic:key", b"new-value")
    assert backend.get("atomic:key") == b"value"
    backend.delete("atomic:key")
    assert backend.get("atomic:key") is None

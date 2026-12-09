import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import ValidationError

from evomesh import AgentApp, Config
from evomesh.tools import FileVersionChanged, workspace_tools


def batch(tmp_path):
    return next(t for t in workspace_tools(tmp_path) if t.name == "edit_file_batch")


def test_sequential_batch_preserves_bytes_and_checks_initial_digest(tmp_path):
    raw = "\ufeff中文🙂\r\nvalue = 1\r\nremove me\nlast\r".encode()
    path = tmp_path / "note.txt"
    path.write_bytes(raw)
    editor = batch(tmp_path)
    args = {
        "path": path.name,
        "expected_sha256": hashlib.sha256(raw).hexdigest(),
        "edits": [
            {"old": "value = 1", "new": "value = 2"},
            {"old": "value = 2", "new": "answer = 2"},
            {"old": "remove me\n", "new": ""},
        ],
    }
    assert editor.invoke(json.dumps(args)) == "Saved note.txt"
    expected = raw.replace(b"value = 1", b"answer = 2").replace(b"remove me\n", b"")
    assert path.read_bytes() == expected
    with pytest.raises(FileVersionChanged):
        editor.invoke(json.dumps(args))
    assert path.read_bytes() == expected


@pytest.mark.parametrize(
    "second",
    [
        {"old": "missing", "new": "replacement"},
        {"old": "aa", "new": "overlap"},
        {"old": "one", "new": "ambiguous"},
        {"old": "target", "new": "x" * 100000},
        {"old": "target", "new": "中" * 40000},
        {"old": "target", "new": "bad\0"},
    ],
)
def test_later_failure_never_opens_destination_for_writing(tmp_path, monkeypatch, second):
    path = tmp_path / "note.txt"
    original = b"target aaa one one"
    path.write_bytes(original)
    real_open = Path.open

    def guarded_open(self, mode="r", *args, **kwargs):
        assert not any(c in mode for c in "wax+"), "Failed batch must not open a writer"
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(ValueError):
        batch(tmp_path).invoke(
            json.dumps(
                {"path": path.name, "edits": [{"old": "target", "new": "changed target"}, second]}
            )
        )
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "edits",
    [
        [],
        [{}],
        [{"old": "x"}],
        [{"old": "x", "new": "y", "extra": 1}],
        [{"old": "x", "new": "y"}] * 65,
    ],
)
def test_invalid_batch_shape_is_rejected_before_io(tmp_path, monkeypatch, edits):
    editor = batch(tmp_path)

    def no_open(*args, **kwargs):
        pytest.fail("Invalid batch must not read or write files")

    monkeypatch.setattr(Path, "open", no_open)
    with pytest.raises(ValidationError):
        editor.invoke(json.dumps({"path": "missing.txt", "edits": edits}))


def test_failed_batch_can_be_corrected_with_private_source_evidence(store, project, tmp_path):
    path = tmp_path / "PRIVATE_FILE.txt"
    path.write_text("PRIVATE_FIRST\nPRIVATE_SECOND")

    class Model:
        calls = 0

        def complete(self, messages, tools):
            self.calls += 1
            if self.calls == 2:
                assert json.loads(messages[-1]["content"])["error"] == "ValueError"
                assert path.read_text() == "PRIVATE_FIRST\nPRIVATE_SECOND"
            if self.calls == 3:
                return {"role": "assistant", "content": "Corrected batch"}
            edits = [
                {"old": "PRIVATE_FIRST", "new": "updated"},
                {"old": "PRIVATE_MISSING" if self.calls == 1 else "PRIVATE_SECOND", "new": "done"},
            ]
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "batch",
                        "function": {
                            "name": "edit_file_batch",
                            "arguments": json.dumps({"path": path.name, "edits": edits}),
                        },
                    }
                ],
            }

    with AgentApp(Config(project=project, workspace=tmp_path), store=store, model=Model()) as app:
        assert app.run("Synthetic batch edit") == "Corrected batch"
        assert app.last_run_metrics["tool_errors"] == 1
    assert path.read_text() == "updated\ndone"
    rows = store.observations(project)
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["tool"] == "edit_file_batch"
    assert detail["source_paths"] == ["src/evomesh/tools.py"]
    assert "PRIVATE" not in json.dumps(rows)

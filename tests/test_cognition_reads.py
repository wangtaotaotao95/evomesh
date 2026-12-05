import hashlib
import io
import json
import os
from pathlib import Path

import pytest

from evomesh import AgentApp, Config
from evomesh.cognition import CognitionStore, SkillLibrary
from evomesh.runtime_store import RuntimeStore


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_special_documents_and_skills_rejected_without_open(
    store, project, tmp_path, monkeypatch, kind
):
    cognition = CognitionStore(RuntimeStore(store, project), tmp_path)
    document = tmp_path / "note.md"
    document.write_text("Synthetic indexed evidence")
    cognition.index_document("note.md")
    document.unlink()
    skill = tmp_path / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    for path in (document, skill):
        os.mkfifo(path) if kind == "fifo" else path.mkdir()
    original = Path.open

    def guarded(path, *args, **kwargs):
        assert path not in (document, skill), "Must reject special files before opening"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    with pytest.raises(ValueError, match="regular"):
        cognition.index_document("note.md")
    assert cognition.search("evidence") == []
    assert len(cognition.list_documents()) == 1  # Do not silently delete SQL records.
    library = SkillLibrary(tmp_path)
    assert library.list() == []
    with pytest.raises(ValueError, match="regular"):
        library.load("sample")


@pytest.mark.parametrize("content", [b"x" * 50001, b"bad\0text", b"\xff"])
def test_skill_catalog_and_load_reject_invalid_text(tmp_path, content):
    skill = tmp_path / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(content)
    library = SkillLibrary(tmp_path)
    assert library.list() == []
    with pytest.raises(ValueError):
        library.load("sample")


def test_catalog_read_is_bounded_even_if_file_grows(tmp_path, monkeypatch):
    skill = tmp_path / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Small when inspected")
    requested = []

    class GrowingFile(io.BytesIO):
        def read(self, size=-1):
            requested.append(size)
            assert size == 50001
            return super().read(size)

    original = Path.open
    monkeypatch.setattr(
        Path,
        "open",
        lambda path, *a, **kw: (
            GrowingFile(b"x" * 60000) if path == skill else original(path, *a, **kw)
        ),
    )
    assert SkillLibrary(tmp_path).list() == []
    assert requested == [50001]


def test_valid_skill_bytes_and_document_limit_preserve_digests(store, project, tmp_path):
    skill = tmp_path / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    raw = "# Synthetic\r\n中文说明\r\n".encode()
    skill.write_bytes(raw)
    library = SkillLibrary(tmp_path)
    assert library.list()[0]["description"] == "Synthetic"
    loaded = library.load("sample")
    assert loaded["content"].encode() == raw
    assert loaded["digest"] == hashlib.sha256(raw).hexdigest()
    cognition = CognitionStore(RuntimeStore(store, project), tmp_path)
    document = tmp_path / "limit.txt"
    document.write_bytes(b"x" * 100000)
    assert (
        cognition.index_document("limit.txt")["digest"]
        == hashlib.sha256(document.read_bytes()).hexdigest()
    )
    document.write_bytes(b"x" * 100001)
    with pytest.raises(ValueError):
        cognition.index_document("limit.txt")
    assert cognition.search("x") == []


@pytest.mark.parametrize(
    "name,arguments,capability",
    [
        ("index_document", {"path": "PRIVATE.md"}, "knowledge"),
        ("read_skill", {"name": "PRIVATE"}, "skills"),
    ],
)
def test_rejected_reads_produce_private_source_evidence(
    store, project, tmp_path, name, arguments, capability
):
    document = tmp_path / "PRIVATE.md"
    document.mkdir()
    skill = tmp_path / "skills" / "PRIVATE" / "SKILL.md"
    skill.mkdir(parents=True)

    class Model:
        def complete(self, messages, tools):
            if messages[-1]["role"] == "tool":
                assert json.loads(messages[-1]["content"])["error"] == "ValueError"
                return {"role": "assistant", "content": "Choose a regular text file"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "read",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                ],
            }

    with AgentApp(
        Config(project=project, repo=tmp_path, workspace=tmp_path), store=store, model=Model()
    ) as app:
        assert app.run("Synthetic read") == "Choose a regular text file"
        assert app.last_run_metrics["tool_errors"] == 1
    rows = store.observations(project)
    assert len(rows) == 1 and rows[0]["kind"] == "tool_error"
    detail = json.loads(rows[0]["detail"])
    assert detail["capability"] == capability
    assert detail["source_paths"] == ["src/evomesh/cognition.py"] + (
        ["src/evomesh/app.py"] if capability == "skills" else []
    )
    assert "PRIVATE" not in rows[0]["detail"]

import hashlib
import json

import pytest
from sqlalchemy import select

from evomesh import AgentApp, Config
from evomesh.cognition import CognitionStore, documents
from evomesh.runtime_store import RuntimeStore


@pytest.mark.parametrize(
    "lines,newline,expected_chunks",
    [
        ([""] * 3000 + ["synthetic needle"], "\n", 2),
        (["x"] * 1500 + ["synthetic needle"], "\n", 2),
        (["中" * 1000, "文" * 999], "\r\n", 1),
        (["中" * 1000, "文" * 1000], "\r\n", 2),
        ([""] * 4002, "\n", 2),
    ],
)
def test_index_counts_separators_and_preserves_every_line(
    store, project, tmp_path, lines, newline, expected_chunks
):
    raw = (newline.join(lines) + newline).encode()
    (tmp_path / "notes.md").write_bytes(raw)
    cognition = CognitionStore(RuntimeStore(store, project), tmp_path)
    receipt = cognition.index_document("notes.md")
    assert receipt["chunks"] == expected_chunks
    assert receipt["digest"] == hashlib.sha256(raw).hexdigest()
    with store.engine.connect() as conn:
        chunks = json.loads(
            conn.execute(
                select(documents.c.chunks).where(documents.c.project == project)
            ).scalar_one()
        )
    reconstructed = []
    next_line = 1
    for chunk in chunks:
        assert len(chunk["text"]) <= 2000
        assert chunk["start_line"] == next_line
        cited = lines[chunk["start_line"] - 1 : chunk["end_line"]]
        assert chunk["text"] == "\n".join(cited)
        reconstructed.extend(cited)
        next_line = chunk["end_line"] + 1
    assert reconstructed == lines


def test_long_line_pieces_retain_citations(store, project, tmp_path):
    (tmp_path / "notes.md").write_text("x" * 5400 + "\nneedle\n")
    cognition = CognitionStore(RuntimeStore(store, project), tmp_path)
    assert cognition.index_document("notes.md")["chunks"] == 3
    hits = cognition.search("needle")
    assert len(hits) == 1
    assert hits[0]["text"] == "x" * 1800 + "\nneedle"
    assert (hits[0]["start_line"], hits[0]["end_line"]) == (1, 2)


def test_assistant_retrieves_bounded_blank_heavy_document(store, project, tmp_path):
    (tmp_path / "notes.md").write_text("\n" * 20000 + "PRIVATE_SYNTHETIC needle\n")

    class Model:
        def complete(self, messages, tools):
            if messages[-1]["role"] == "tool":
                hits = json.loads(messages[-1]["content"])
                assert len(hits) == 1 and len(hits[0]["text"]) <= 2000
                assert "PRIVATE_SYNTHETIC" in hits[0]["text"]
                assert hits[0]["end_line"] == 20001
                return {"role": "assistant", "content": "Found notes.md:20001"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "search",
                        "type": "function",
                        "function": {
                            "name": "search_knowledge",
                            "arguments": '{"query":"needle"}',
                        },
                    }
                ],
            }

    with AgentApp(
        Config(project=project, repo=tmp_path, workspace=tmp_path), store=store, model=Model()
    ) as app:
        app.cognition.index_document("notes.md")
        assert app.run("Find synthetic reference") == "Found notes.md:20001"
        assert app.last_run_metrics["tool_output_truncations"] == 0
        assert app.last_run_metrics["tool_errors"] == 0
        assert "PRIVATE_SYNTHETIC" not in json.dumps(app.learning.list())
    assert store.observations(project) == []

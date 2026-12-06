import hashlib
import json

import pytest

from evomesh import AgentApp, Config
from evomesh.tools import FileVersionChanged, workspace_tools


@pytest.mark.parametrize("raw", [b"needle\r\nneedle\n", "\ufeffneedle 中文🙂\r\n".encode()])
def test_search_digest_is_of_original_bytes_and_supports_guarded_edit(tmp_path, raw):
    path = tmp_path / "note.txt"
    path.write_bytes(raw)
    tools = {tool.name: tool for tool in workspace_tools(tmp_path)}
    page = json.loads(tools["search_files"].invoke('{"query":"needle","limit":1}'))
    digest = page["matches"][0]["sha256"]
    assert digest == hashlib.sha256(raw).hexdigest()
    read = json.loads(
        tools["read_file_chunk"].invoke(json.dumps({"path": "note.txt", "expected_sha256": digest}))
    )
    assert read["content"].encode() == raw
    tools["edit_file"].invoke(
        json.dumps(
            {
                "path": "note.txt",
                "old": raw.decode(),
                "new": "updated\r\n",
                "expected_sha256": digest,
            }
        )
    )
    assert path.read_bytes() == b"updated\r\n"
    with pytest.raises(FileVersionChanged):
        tools["write_file"].invoke(
            json.dumps({"path": "note.txt", "content": "stale", "expected_sha256": digest})
        )
    assert path.read_bytes() == b"updated\r\n"


def test_changed_search_hit_stops_edit_and_records_private_evidence(store, project, tmp_path):
    path = tmp_path / "PRIVATE_NOTE.txt"
    path.write_text("PRIVATE_NEEDLE original")

    class Model:
        step = 0

        def complete(self, messages, tools):
            self.step += 1
            if self.step == 1:
                name, args = "search_files", {"query": "PRIVATE_NEEDLE"}
            elif self.step == 2:
                hit = json.loads(messages[-1]["content"])["matches"][0]
                path.write_text("PRIVATE_NEEDLE changed")
                name, args = (
                    "edit_file",
                    {
                        "path": hit["path"],
                        "old": "PRIVATE_NEEDLE",
                        "new": "replaced",
                        "expected_sha256": hit["sha256"],
                    },
                )
            else:
                assert json.loads(messages[-1]["content"])["error"] == "FileVersionChanged"
                return {"role": "assistant", "content": "Reread before editing"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "fixture",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }

    with AgentApp(Config(project=project, workspace=tmp_path), store=store, model=Model()) as app:
        assert app.run("Synthetic search and edit") == "Reread before editing"
        assert app.last_run_metrics["tool_errors"] == 1
    assert path.read_text() == "PRIVATE_NEEDLE changed"
    rows = store.observations(project)
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["error"] == "FileVersionChanged"
    assert detail["source_paths"] == ["src/evomesh/tools.py"]
    assert "PRIVATE" not in json.dumps(rows)

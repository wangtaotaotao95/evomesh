import json
import sys

import pytest

from evomesh import Agent
from evomesh.evolution import Integrator, git, revision, source_file


def call(name, **arguments):
    return {
        "role": "assistant",
        "tool_calls": [
            {"id": "fixture", "function": {"name": name, "arguments": json.dumps(arguments)}}
        ],
    }


class Script:
    def __init__(self, messages):
        self.messages = iter(messages)
        self.received = []

    def complete(self, messages, tools):
        self.received.append(list(messages))
        return next(self.messages)


def repository(tmp_path, source):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / "PRIVATE.txt").write_bytes(source.encode())
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Synthetic source")
    return repo


def proposal(content):
    return call(
        "propose_evolution",
        target="code",
        rationale="Synthetic change",
        files=[
            {"path": "new.txt", "content": "new"},
            {"path": "PRIVATE.txt", "content": content},
        ],
    )


@pytest.mark.parametrize("proactive", [False, True])
@pytest.mark.parametrize("content", [None, "replacement"])
@pytest.mark.parametrize("read", ["none", "partial", "eof"])
def test_partial_replacement_or_deletion_saves_no_proposal(
    store, project, tmp_path, proactive, content, read
):
    source = "PRIVATE original contents"
    repo = repository(tmp_path, source)
    store.observe(project, "fixture", "feedback", "Synthetic evidence")
    steps = []
    if read != "none":
        steps.append(
            call(
                "read_source",
                path="PRIVATE.txt",
                offset=len(source) if read == "eof" else 0,
                limit=2,
            )
        )
    steps.extend([proposal(content), {"role": "assistant", "content": "Read more source first"}])
    model = Script(steps)
    agent = Agent(model, store, [], project=project, repo=repo)
    assert agent.reflect(proactive=proactive) == []
    failure = json.loads(model.received[-1][-1]["content"])
    assert failure["error"] == "IncompleteSourceRead"
    assert "fully_read" in failure["feedback"]
    assert store.list(project) == []
    assert (repo / "PRIVATE.txt").read_text() == source
    assert not (repo / "new.txt").exists()
    row = next(r for r in store.observations(project) if r["kind"] == "tool_error")
    detail = json.loads(row["detail"])
    assert detail["capability"] == "evolution"
    assert detail["source_paths"] == ["src/evomesh/agent.py", "src/evomesh/evolution.py"]
    assert "PRIVATE" not in json.dumps(row)


@pytest.mark.parametrize("content", [None, "replacement\r\n"])
def test_out_of_order_overlapping_reads_allow_gated_integration_after_gap_filled(
    store, project, tmp_path, content
):
    source = "中文🙂 abcdefghijklmnop\r\n"
    repo = repository(tmp_path, source)
    base = revision(repo)
    evidence = store.observe(project, "fixture", "feedback", "Synthetic evidence")
    steps = [
        call("read_source", path="PRIVATE.txt", offset=5, limit=6),
        call("read_source", path="PRIVATE.txt", offset=0, limit=3),
        call("read_source", path="PRIVATE.txt", offset=2, limit=3),
        proposal(content),
        call("read_source", path="PRIVATE.txt", offset=11),
        proposal(content),
        {"role": "assistant", "content": "Submitted"},
    ]
    model = Script(steps)
    ids = Agent(model, store, [], project=project, repo=repo).reflect(proactive=True)
    assert len(ids) == 1
    for step in (1, 2, 3):
        assert json.loads(model.received[step][-1]["content"])["fully_read"] is False
    assert json.loads(model.received[4][-1]["content"])["error"] == "IncompleteSourceRead"
    assert json.loads(model.received[5][-1]["content"])["fully_read"] is True
    assert store.list(project)[0]["observation_ids"] == [evidence]
    check = "from pathlib import Path; assert Path('new.txt').read_text() == 'new'; " + (
        "assert not Path('PRIVATE.txt').exists()"
        if content is None
        else "assert Path('PRIVATE.txt').read_bytes() == b'replacement\\r\\n'"
    )
    result = Integrator(store, repo, project, [[sys.executable, "-c", check]]).once()
    assert result["status"] == "integrated"
    assert source_file(repo, result["commit"], "PRIVATE.txt") == (
        None if content is None else content.encode()
    )
    assert revision(repo) == base
    assert (repo / "PRIVATE.txt").read_bytes() == source.encode()


def test_read_of_empty_existing_file_and_creation_of_new_file(store, project, tmp_path):
    repo = repository(tmp_path, "")
    store.observe(project, "fixture", "feedback", "Synthetic evidence")
    model = Script(
        [
            call("read_source", path="PRIVATE.txt"),
            proposal("populated"),
            {"role": "assistant", "content": "Submitted"},
        ]
    )
    assert len(Agent(model, store, [], project=project, repo=repo).reflect()) == 1
    assert json.loads(model.received[1][-1]["content"])["fully_read"] is True


def test_read_coverage_does_not_carry_into_another_review(store, project, tmp_path):
    repo = repository(tmp_path, "original")
    store.observe(project, "fixture", "feedback", "Synthetic evidence")
    agent = Agent(
        Script(
            [
                call("read_source", path="PRIVATE.txt"),
                {"role": "assistant", "content": "Inspected"},
            ]
        ),
        store,
        [],
        project=project,
        repo=repo,
    )
    assert agent.reflect() == []
    model = Script([proposal(None), {"role": "assistant", "content": "Read again"}])
    agent.model = model
    assert agent.reflect() == []
    assert json.loads(model.received[-1][-1]["content"])["error"] == "IncompleteSourceRead"
    assert store.list(project) == []

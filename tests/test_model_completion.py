import json

import httpx
import pytest

from evomesh import Agent, AgentApp, Config
from evomesh.evolution import git
from evomesh.models import ChatModel, ModelContentFiltered, ModelOutputTruncated

ERRORS = [("length", ModelOutputTruncated), ("content_filter", ModelContentFiltered)]


def tool_call(name="write_file", arguments=None):
    return {
        "role": "assistant",
        "tool_calls": [
            {
                "id": "fixture",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(
                        arguments or {"path": "PRIVATE_FILE.txt", "content": "PRIVATE_CONTENT"}
                    ),
                },
            }
        ],
    }


@pytest.mark.parametrize("reason,error_type", ERRORS)
@pytest.mark.parametrize("with_tool", [False, True])
def test_incomplete_choice_preserves_history_and_never_executes_tools(
    store, project, tmp_path, monkeypatch, reason, error_type, with_tool
):
    requests = []
    phase = "good"

    def post(*args, **kwargs):
        requests.append(kwargs)
        if phase == "good":
            choice = {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Prior answer"},
            }
        else:
            choice = {
                "finish_reason": reason,
                "message": tool_call()
                if with_tool
                else {
                    "role": "assistant",
                    "content": "PRIVATE_PARTIAL_ANSWER",
                    "reasoning_content": "PRIVATE_THOUGHT",
                },
            }
        return httpx.Response(200, json={"choices": [choice]})

    monkeypatch.setattr(httpx, "post", post)
    model = ChatModel("fixture", "https://PRIVATE_ENDPOINT.invalid/v1", "PRIVATE_KEY")
    with AgentApp(Config(project=project, workspace=tmp_path), store=store, model=model) as app:
        assert app.run("Prior request", session="fixture") == "Prior answer"
        history = app.state.session("fixture")
        phase = "bad"
        events = []
        with pytest.raises(error_type) as error:
            app.run("PRIVATE_TASK", session="fixture", on_event=events.append)
        metrics = app.last_run_metrics
        assert metrics["model_calls"] == metrics["model_errors"] == 1
        assert metrics["tool_calls"] == metrics["tool_errors"] == 0
        assert metrics["status"] == "failed"
        assert app.state.session("fixture") == history
        assert not any(e["kind"] == "tool_started" for e in events)
        assert len(requests) == 2  # No automatic retry of the incomplete response.
        phase = "good"
        assert app.run("Explicit new request", session="fixture") == "Prior answer"
    assert not (tmp_path / "PRIVATE_FILE.txt").exists()
    rows = store.observations(project)
    assert len(rows) == 1 and rows[0]["kind"] == "model_error"
    detail = json.loads(rows[0]["detail"])
    assert detail["error"] == error_type.__name__
    assert detail["source_paths"] == ["src/evomesh/models.py"]
    assert "PRIVATE" not in str(error.value) + json.dumps(rows) + json.dumps(metrics)


@pytest.mark.parametrize("reason,error_type", ERRORS)
def test_incomplete_later_reply_preserves_earlier_effect_without_replay(
    store, project, tmp_path, monkeypatch, reason, error_type
):
    requests = []

    def post(*args, **kwargs):
        requests.append(kwargs)
        message = tool_call(
            arguments={"path": "receipt.txt", "content": "once", "create_only": True}
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls" if len(requests) == 1 else reason,
                        "message": message,
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    with AgentApp(
        Config(project=project, workspace=tmp_path),
        store=store,
        model=ChatModel("fixture", "https://example.invalid/v1"),
    ) as app:
        with pytest.raises(error_type):
            app.run("Synthetic write", session="fixture")
        assert app.last_run_metrics["tool_calls"] == 1
        assert app.last_run_metrics["tool_errors"] == 0
        assert app.last_run_metrics["model_errors"] == 1
        assert app.state.session("fixture") == []
    assert len(requests) == 2
    assert (tmp_path / "receipt.txt").read_text() == "once"


@pytest.mark.parametrize("reason", ["stop", "tool_calls", None, "omitted", "vendor_complete"])
def test_other_finish_metadata_preserves_message_validation_and_reasoning(monkeypatch, reason):
    message = {**tool_call(), "reasoning_content": "Synthetic continuation"}
    choice = {"message": message}
    if reason != "omitted":
        choice["finish_reason"] = reason
    monkeypatch.setattr(
        httpx, "post", lambda *a, **kw: httpx.Response(200, json={"choices": [choice]})
    )
    assert ChatModel("fixture", "https://example.invalid/v1").complete([], []) == message


@pytest.mark.parametrize("reason,error_type", ERRORS)
def test_incomplete_reflection_cannot_save_proposal(
    store, project, tmp_path, monkeypatch, reason, error_type
):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "SOUL.md").write_text("Synthetic soul")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Synthetic source")
    store.observe(project, "fixture", "feedback", "Improve synthetic soul")
    requests = []

    def post(*args, **kwargs):
        requests.append(kwargs)
        if len(requests) == 1:
            choice = {
                "finish_reason": "tool_calls",
                "message": tool_call("read_source", {"path": "SOUL.md"}),
            }
        else:
            choice = {
                "finish_reason": reason,
                "message": tool_call(
                    "propose_evolution",
                    {
                        "target": "soul",
                        "rationale": "Synthetic improvement",
                        "files": [{"path": "SOUL.md", "content": "Changed soul"}],
                    },
                ),
            }
        return httpx.Response(200, json={"choices": [choice]})

    monkeypatch.setattr(httpx, "post", post)
    model = ChatModel("fixture", "https://example.invalid/v1")
    with pytest.raises(error_type):
        Agent(model, store, [], project=project, repo=tmp_path).reflect()
    assert len(requests) == 2 and store.list(project) == []
    assert (tmp_path / "SOUL.md").read_text() == "Synthetic soul"

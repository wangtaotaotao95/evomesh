import json

import pytest
from jsonschema import ValidationError

from evomesh import AgentApp, Config, tool
from evomesh.tools import InvalidToolArguments


@pytest.mark.parametrize(
    "arguments",
    [
        '{"payload": NaN}',
        '{"payload": Infinity}',
        '{"payload": -Infinity}',
        '{"payload": 1e400}',
        '{"payload": -1e400}',
        '{"payload": {"nested": [NaN]}}',
        '{"payload": "first", "payload": "last"}',
        '{"payload": {"key": 1, "key": 2}}',
        r'{"payload": {"key": 1, "\u006bey": 2}}',
    ],
)
def test_reject_ambiguous_or_nonfinite_arguments_before_handler(arguments):
    from evomesh.tools import Tool, object_schema

    calls = []
    item = Tool(
        "capture", "Fixture", object_schema({"payload": {}}), lambda payload: calls.append(payload)
    )
    with pytest.raises(InvalidToolArguments):
        item.invoke(arguments)
    assert calls == []


def test_valid_json_and_schema_validation_are_preserved():
    seen = []

    @tool
    def capture(payload: list[dict[str, float | str | None]]) -> list:
        seen.append(payload)
        return payload

    values = [{"x": 1.25e200, "y": -0.5, "label": "NaN", "empty": None}, {"x": 42}]
    assert json.loads(capture.invoke(json.dumps({"payload": values}))) == values
    assert seen == [values]
    with pytest.raises(ValidationError):
        capture.invoke('{"payload": false}')
    with pytest.raises(json.JSONDecodeError):
        capture.invoke('{"payload":')
    assert seen == [values]


@pytest.mark.parametrize("policy_enabled", [False, True])
@pytest.mark.parametrize(
    "invalid",
    [
        '{"value": 1, "value": 2, "PRIVATE_ARGUMENT": "PRIVATE_VALUE"}',
        '{"value": NaN, "PRIVATE_ARGUMENT": "PRIVATE_VALUE"}',
        '{"value": 1e400, "PRIVATE_ARGUMENT": "PRIVATE_VALUE"}',
    ],
)
def test_argument_failure_can_be_corrected_without_private_ledger_data(
    store, project, tmp_path, policy_enabled, invalid
):
    calls, policy_calls = [], []

    @tool(source_paths=("src/evomesh/app.py",))
    def capture(value: float) -> str:
        calls.append(value)
        return "captured"

    class Model:
        step = 0

        def complete(self, messages, tools):
            self.step += 1
            if self.step == 1:
                arguments = invalid
            elif self.step == 2:
                feedback = json.loads(messages[-1]["content"])
                assert feedback["error"] == "InvalidToolArguments"
                assert "unique object keys" in feedback["hint"]
                assert calls == policy_calls == []
                arguments = '{"value": 2}'
            else:
                assert messages[-1]["content"] == "captured"
                return {"role": "assistant", "content": "Corrected"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {"id": "fixture", "function": {"name": "capture", "arguments": arguments}}
                ],
            }

    def policy(name, arguments):
        policy_calls.append((name, arguments))
        return True

    with AgentApp(
        Config(project=project, workspace=tmp_path),
        store=store,
        model=Model(),
        tools=[capture],
        before_tool=policy if policy_enabled else None,
    ) as app:
        assert app.run("Synthetic argument correction") == "Corrected"
        assert app.last_run_metrics["tool_errors"] == 1
    assert calls == [2]
    assert policy_calls == ([("capture", {"value": 2})] if policy_enabled else [])
    rows = store.observations(project)
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["error"] == "InvalidToolArguments"
    assert detail["source_paths"] == ["src/evomesh/app.py", "src/evomesh/tools.py"]
    assert "PRIVATE" not in json.dumps(rows)


def test_duplicate_path_does_not_write_either_destination(tmp_path):
    from evomesh.tools import workspace_tools

    (tmp_path / "first.txt").write_text("original")
    writer = next(item for item in workspace_tools(tmp_path) if item.name == "write_file")
    with pytest.raises(InvalidToolArguments):
        writer.invoke('{"path":"first.txt","path":"second.txt","content":"changed"}')
    assert (tmp_path / "first.txt").read_text() == "original"
    assert not (tmp_path / "second.txt").exists()

import json
import sys
from contextlib import contextmanager

import pytest

from evomesh import AgentApp, Config, Tool
from evomesh.evaluation import compare_reports, evaluate
from evomesh.evolution import Integrator, git, make_change, revision, submit
from evomesh.tools import object_schema


@pytest.mark.parametrize("value", [None, "probe", [], [""], [1], ["x" * 12001], ["x"] * 101])
def test_invalid_success_requirements_fail_before_factory(value):
    def factory():
        pytest.fail("Invalid suite must not execute an app")

    with pytest.raises(ValueError):
        evaluate(
            factory, [{"name": "fixture", "prompt": "Inspect", "required_successful_tools": value}]
        )


def factory_for(tmp_path, mode):
    class Model:
        calls = 0

        def complete(self, messages, tools):
            if self.calls and (mode != "recovered" or self.calls == 2):
                return {"role": "assistant", "content": "Completed PRIVATE_ANSWER"}
            self.calls += 1
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "fixture",
                        "function": {
                            "name": "probe",
                            "arguments": json.dumps({"attempt": self.calls}),
                        },
                    }
                ],
            }

    def handler(attempt):
        if mode == "raised" or (mode == "recovered" and attempt == 1):
            raise ValueError("PRIVATE_EXCEPTION")
        return {"failed": mode == "reported", "body": "PRIVATE_RESULT"}

    def factory():
        return AgentApp(
            Config(database_url="sqlite:///:memory:", workspace=tmp_path),
            model=Model(),
            tools=[
                Tool(
                    "probe",
                    "Fixture",
                    object_schema({"attempt": {"type": "integer"}}),
                    handler,
                    result_is_error=lambda output: json.loads(output)["failed"],
                )
            ],
            before_tool=(lambda *args: False) if mode == "denied" else None,
        )

    return factory


def suite():
    return [
        {
            "name": "probe",
            "prompt": "PRIVATE_PROMPT",
            "contains": ["Completed"],
            "required_tools": ["probe"],
            "required_successful_tools": ["probe"],
        }
    ]


@pytest.mark.parametrize("mode", ["raised", "reported", "denied", "recovered", "ok"])
def test_success_requirement_distinguishes_attempt_failure_and_recovery(tmp_path, mode):
    report = evaluate(factory_for(tmp_path, mode), suite())
    row = report["cases"][0]
    assert row["checks"]["required_tools"] and row["checks"]["contains"]
    assert row["checks"]["completed"]
    assert row["checks"]["required_successful_tools"] is (mode in {"ok", "recovered"})
    assert report["passed"] is (mode in {"ok", "recovered"})
    assert row["metrics"]["tool_errors"] == (0 if mode == "ok" else 1)
    assert "PRIVATE" not in json.dumps(report)


@pytest.mark.parametrize("receipt", [None, {}, {"outcome": "error"}])
def test_missing_success_receipt_fails_closed(receipt):
    class App:
        last_run_metrics = {"status": "succeeded"}

        def run(self, prompt, *, session, on_event):
            on_event({"kind": "tool_started", "tool": "probe"})
            if receipt is not None:
                on_event({"kind": "tool_completed", "tool": "probe", **receipt})
            return "Completed"

    @contextmanager
    def factory():
        yield App()

    report = evaluate(factory, suite())
    assert report["cases"][0]["checks"]["required_tools"]
    assert not report["passed"]


def test_success_requirements_check_every_tool_and_participate_in_regression(tmp_path):
    cases = suite()
    baseline = evaluate(factory_for(tmp_path, "ok"), cases)
    candidate = evaluate(factory_for(tmp_path, "reported"), cases)
    assert compare_reports(baseline, candidate)["regressions"] == ["probe"]
    cases[0]["required_successful_tools"].append("not_called")
    changed = evaluate(factory_for(tmp_path, "ok"), cases)
    assert not changed["passed"]
    with pytest.raises(ValueError, match="identical"):
        compare_reports(baseline, changed)


def test_success_gate_rejects_failed_tool_candidate_and_integrates_correction(
    store, project, tmp_path
):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "candidate.py").write_text("FAILED = True\n")
    (tmp_path / "suite.json").write_text(json.dumps(suite()))
    (tmp_path / "fixture.py").write_text("""from contextlib import contextmanager
from tempfile import TemporaryDirectory
from pathlib import Path
from evomesh import AgentApp, Config, Tool
from evomesh.tools import object_schema
from candidate import FAILED
class Model:
    def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return {"role": "assistant", "content": "Completed"}
        return {"role": "assistant", "tool_calls": [{"id": "probe",
            "function": {"name": "probe", "arguments": "{}"}}]}
@contextmanager
def create_app():
    with TemporaryDirectory() as temp:
        probe = Tool("probe", "Fixture", object_schema({}), lambda: "PRIVATE_RESULT",
                     result_is_error=lambda output: FAILED)
        with AgentApp(Config(database_url="sqlite:///:memory:", workspace=Path(temp)),
                      model=Model(), tools=[probe]) as app:
            yield app
""")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Synthetic tool success gate")
    base = revision(tmp_path)
    gate = Integrator(
        store,
        tmp_path,
        project,
        [
            [
                sys.executable,
                "-m",
                "evomesh.cli",
                "evaluate",
                "suite.json",
                "--factory",
                "fixture:create_app",
            ]
        ],
    )
    for failed, status in [(True, "rejected"), (False, "integrated")]:
        identifier = submit(
            store,
            tmp_path,
            project=project,
            instance="fixture",
            target="tool",
            rationale="Require successful tool completion",
            base=base,
            changes=[
                make_change(tmp_path, base, "candidate.py", f"FAILED = {failed}\n# candidate\n")
            ],
        )
        result = gate.once()
        assert result["id"] == identifier and result["status"] == status
        assert revision(tmp_path) == base
        if status == "rejected":
            assert '"required_successful_tools": false' in result["report"]
            assert revision(tmp_path, "evolution/main") == base
        else:
            assert revision(tmp_path, "evolution/main") == result["commit"]
        assert "PRIVATE_RESULT" not in result["report"]

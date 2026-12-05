import json
import sys
from contextlib import contextmanager

import pytest

from evomesh import AgentApp, Config, Tool
from evomesh.evaluation import compare_reports, evaluate
from evomesh.evolution import Integrator, git, make_change, revision, submit
from evomesh.tools import object_schema


@pytest.mark.parametrize("metric", ["tool_output_truncations", "context_compactions"])
@pytest.mark.parametrize("value", [-1, True, 1.5, "1", None])
def test_invalid_information_budgets_rejected_before_factory(metric, value):
    def factory():
        pytest.fail("Invalid suite must not execute tools")

    with pytest.raises(ValueError):
        evaluate(factory, [{"name": "fixture", "prompt": "Inspect", "max_" + metric: value}])


@pytest.mark.parametrize("metric", ["tool_output_truncations", "context_compactions"])
def test_information_budget_detects_regression_despite_correct_answer(tmp_path, metric):
    size = 100

    class Model:
        def complete(self, messages, tools):
            if messages[-1]["role"] == "tool":
                return {"role": "assistant", "content": "Completed"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "fixture",
                        "type": "function",
                        "function": {"name": "inspect", "arguments": "{}"},
                    }
                ],
            }

    def factory():
        app = AgentApp(
            Config(
                database_url="sqlite:///:memory:",
                workspace=tmp_path,
                context_chars=16000 if metric == "context_compactions" else 120000,
            ),
            model=Model(),
        )
        app.tools = {
            "inspect": Tool(
                "inspect",
                "Synthetic result",
                object_schema({}),
                lambda: "PRIVATE_BODY" + "x" * size,
            )
        }
        return app

    suite = [
        {"name": "information", "prompt": "Inspect", "contains": ["Completed"], "max_" + metric: 0}
    ]
    baseline = evaluate(factory, suite)
    assert baseline["passed"]
    size = 21000 if metric == "tool_output_truncations" else 19000
    candidate = evaluate(factory, suite)
    row = candidate["cases"][0]
    assert row["checks"]["completed"] and row["checks"]["contains"]
    assert row["metrics"][metric] == 1 and not candidate["passed"]
    assert compare_reports(baseline, candidate)["regressions"] == ["information"]
    assert "PRIVATE_BODY" not in json.dumps(candidate)
    suite[0]["max_" + metric] = 1
    allowed = evaluate(factory, suite)
    assert allowed["passed"]
    with pytest.raises(ValueError, match="identical"):
        compare_reports(candidate, allowed)


@pytest.mark.parametrize("metric", ["tool_output_truncations", "context_compactions"])
def test_missing_information_metric_fails_closed(metric):
    class OldApp:
        last_run_metrics = {"status": "succeeded"}

        def run(self, *args, **kwargs):
            return "Completed"

    @contextmanager
    def factory():
        yield OldApp()

    report = evaluate(factory, [{"name": "old", "prompt": "Inspect", "max_" + metric: 0}])
    assert not report["passed"] and not report["cases"][0]["checks"]["max_" + metric]


def test_information_loss_gate_rejects_candidate_before_integration(store, project, tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "candidate.py").write_text("SIZE = 10\n")
    (tmp_path / "suite.json").write_text(
        json.dumps(
            [
                {
                    "name": "information",
                    "prompt": "Inspect",
                    "contains": ["Completed"],
                    "max_tool_output_truncations": 0,
                }
            ]
        )
    )
    (tmp_path / "fixture.py").write_text("""from contextlib import contextmanager
from tempfile import TemporaryDirectory
from pathlib import Path
from evomesh import AgentApp, Config, Tool
from evomesh.tools import object_schema
from candidate import SIZE
class Model:
    def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return {"role": "assistant", "content": "Completed"}
        return {"role": "assistant", "tool_calls": [{"id": "read", "type": "function",
            "function": {"name": "inspect", "arguments": "{}"}}]}
@contextmanager
def create_app():
    with TemporaryDirectory() as temp:
        config = Config(database_url="sqlite:///:memory:", workspace=Path(temp))
        with AgentApp(config, model=Model()) as app:
            inspect = Tool("inspect", "Fixture", object_schema({}), lambda: "x" * SIZE)
            app.tools = {"inspect": inspect}
            yield app
""")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Synthetic information gate")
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
    for size, status in [(21000, "rejected"), (100, "integrated")]:
        identifier = submit(
            store,
            tmp_path,
            project=project,
            instance="fixture",
            target="tool",
            rationale="Preserve tool information",
            base=base,
            changes=[make_change(tmp_path, base, "candidate.py", f"SIZE = {size}\n")],
        )
        result = gate.once()
        assert result["id"] == identifier and result["status"] == status
        assert revision(tmp_path) == base
        if status == "rejected":
            assert '"max_tool_output_truncations": false' in result["report"]
            assert revision(tmp_path, "evolution/main") == base
        else:
            assert revision(tmp_path, "evolution/main") == result["commit"]

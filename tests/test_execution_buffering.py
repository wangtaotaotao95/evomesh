import json
import signal
import subprocess

import pytest

from evomesh import AgentApp, Config
from evomesh.capabilities import ExecutionTimeout, execute_code_tool


@pytest.mark.parametrize(
    "ending,exit_code",
    [
        ("os._exit(7)", 7),
        ("os.kill(os.getpid(), signal.SIGTERM)", -signal.SIGTERM),
    ],
)
def test_python_output_survives_abrupt_exit_in_write_order(tmp_path, ending, exit_code):
    code = (
        "import os, sys, signal; "
        "sys.stdout.write('first 中文🙂'); sys.stderr.write('second'); " + ending
    )
    result = json.loads(execute_code_tool(tmp_path).invoke(json.dumps({"code": code})))
    assert result["exit_code"] == exit_code
    assert result["output"] == "first 中文🙂second"
    assert result["output_bytes"] == len("first 中文🙂second".encode())
    assert not result["truncated"]


@pytest.mark.parametrize("content", ["Progress before timeout\n", "中文🙂 without newline"])
def test_python_print_without_flush_survives_timeout_and_process_is_reaped(
    tmp_path, monkeypatch, content
):
    processes = []
    real_popen = subprocess.Popen

    def tracked(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr("evomesh.capabilities.subprocess.Popen", tracked)
    code = f"import time; print({content!r}, end=''); time.sleep(30)"
    with pytest.raises(ExecutionTimeout) as raised:
        execute_code_tool(tmp_path, timeout=1).invoke(json.dumps({"code": code}))
    assert raised.value.output == content.encode()
    assert raised.value.output_bytes == len(content.encode())
    assert raised.value.model_result()["feedback"] == content
    assert len(processes) == 1 and processes[0].returncode is not None
    assert processes[0].stdout.closed and processes[0].stdin.closed


def test_unbuffered_progress_reaches_model_without_entering_shared_evidence(
    store, project, tmp_path
):
    class Model:
        calls = 0

        def complete(self, messages, tools):
            self.calls += 1
            if messages[-1]["role"] == "tool":
                result = json.loads(messages[-1]["content"])
                assert result["error"] == "ExecutionTimeout"
                assert result["feedback"] == "PRIVATE_PROGRESS"
                assert result["output_bytes"] == len("PRIVATE_PROGRESS")
                assert not result["feedback_truncated"]
                return {"role": "assistant", "content": "Inspect progress before retrying"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "fixture",
                        "function": {
                            "name": "execute_code",
                            "arguments": json.dumps(
                                {
                                    "code": "import time; print('PRIVATE_PROGRESS', end=''); "
                                    "time.sleep(30)"
                                }
                            ),
                        },
                    }
                ],
            }

    model = Model()
    with AgentApp(
        Config(project=project, workspace=tmp_path),
        store=store,
        model=model,
        tools=[execute_code_tool(tmp_path, timeout=1)],
    ) as app:
        assert app.run("Synthetic progress") == "Inspect progress before retrying"
        assert app.last_run_metrics["tool_errors"] == 1
        assert app.last_run_metrics["tool_output_truncations"] == 0
    assert model.calls == 2
    rows = store.observations(project)
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["capability"] == "execution"
    assert detail["error"] == "ExecutionTimeout"
    assert detail["source_paths"] == ["src/evomesh/capabilities.py", "src/evomesh/processes.py"]
    assert "PRIVATE_PROGRESS" not in json.dumps(rows)

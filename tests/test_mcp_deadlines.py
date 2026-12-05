import threading

import pytest

from evomesh.mcp import MCPConnection


@pytest.mark.parametrize(
    "timeout",
    [
        0,
        -1,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        "30",
        None,
        10**1000,
        threading.TIMEOUT_MAX,
        threading.TIMEOUT_MAX + 1,
    ],
    ids=[
        "zero",
        "negative",
        "nan",
        "inf",
        "negative-inf",
        "bool",
        "string",
        "none",
        "overflow",
        "grace-overflow",
        "thread-overflow",
    ],
)
def test_invalid_mcp_timeout_cannot_start_background_work(monkeypatch, timeout):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid MCP timeout must fail before constructing a thread")

    monkeypatch.setattr("evomesh.mcp.threading.Thread", forbidden)
    with pytest.raises(ValueError, match="timeout"):
        MCPConnection("fixture", ["synthetic-server"], timeout=timeout)


@pytest.mark.parametrize("timeout", [0.1, 1, 30, threading.TIMEOUT_MAX - 6])
def test_finite_mcp_timeouts_preserve_connection_lifecycle(monkeypatch, timeout):
    # Exercise the actual thread/event startup without requiring optional MCP or a process.
    def ready(self):
        self.ready.set()

    monkeypatch.setattr(MCPConnection, "_thread", ready)
    with MCPConnection("fixture", ["synthetic-server"], timeout=timeout) as connection:
        assert connection.timeout == timeout
        assert connection.ready.is_set()
    assert not connection.thread.is_alive()

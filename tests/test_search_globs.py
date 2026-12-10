import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import ValidationError

from evomesh.tools import workspace_tools


def search(root, **arguments):
    tool = next(item for item in workspace_tools(root) if item.name == "search_files")
    return json.loads(tool.invoke(json.dumps({"query": "needle", **arguments})))


def test_filter_precedes_reads_and_file_quota(tmp_path, monkeypatch):
    for index in range(1001):
        (tmp_path / f"{index:04}.dat").write_bytes(b"needle\0")
    source = tmp_path / "z.py"
    raw = "needle 中文\r\n".encode()
    source.write_bytes(raw)
    original = Path.open

    def checked(path, *args, **kwargs):
        assert path.suffix != ".dat", "Excluded files must not be opened"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", checked)
    page = search(tmp_path, glob="*.py")
    assert page["scanned_files"] == 1 and page["skipped_files"] == 0
    assert page["next_offset"] is None and not page["truncated"]
    assert page["matches"] == [
        {
            "path": "z.py",
            "line": 1,
            "text": "needle 中文",
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    ]


@pytest.mark.parametrize(
    "pattern,expected",
    [
        ("*.py", ["root.py", "src/a.py", "src/nested/b.py"]),
        ("src/*.py", ["src/a.py", "src/nested/b.py"]),
        ("src/?.py", ["src/a.py"]),
        ("src/[ab].py", ["src/a.py"]),
        ("*.PY", ["upper.PY"]),
        ("missing/*", []),
    ],
)
def test_workspace_relative_case_sensitive_patterns_and_pagination(tmp_path, pattern, expected):
    for path in ("root.py", "src/a.py", "src/nested/b.py", "upper.PY", "note.txt", ".hidden.py"):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("needle\nneedle\n")
    matches, offset = [], 0
    while True:
        page = search(tmp_path, glob=pattern, offset=offset, limit=1)
        assert not page["scan_limit_reached"]
        matches.extend((m["path"], m["line"]) for m in page["matches"])
        offset = page["next_offset"]
        if offset is None:
            break
    assert matches == [(path, line) for path in expected for line in (1, 2)]
    # A scoped directory or explicit file keeps the workspace-root pattern basis.
    scoped = search(tmp_path, path="src", glob="src/*.py")
    assert {m["path"] for m in scoped["matches"]} == {"src/a.py", "src/nested/b.py"}
    assert search(tmp_path, path="src/a.py", glob="*.txt")["scanned_files"] == 0


@pytest.mark.parametrize("pattern", ["", "x" * 513, "bad\0pattern", True, 3])
def test_invalid_patterns_fail_before_file_reads(tmp_path, monkeypatch, pattern):
    (tmp_path / "note.txt").write_text("needle")

    def forbidden(*args, **kwargs):
        pytest.fail("Invalid glob must be rejected before file access")

    monkeypatch.setattr(Path, "open", forbidden)
    with pytest.raises((ValueError, ValidationError)):
        search(tmp_path, glob=pattern)


def test_glob_does_not_override_workspace_boundaries(tmp_path):
    (tmp_path / ".env").write_text("needle")
    with pytest.raises(ValueError):
        search(tmp_path, path=".env", glob="*")
    with pytest.raises(ValueError):
        search(tmp_path, path="../", glob="*.py")

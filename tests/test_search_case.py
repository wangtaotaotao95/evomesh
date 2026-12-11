import hashlib
import json

import pytest
from jsonschema import ValidationError

from evomesh.evolution import git, revision
from evomesh.source_search import search_source_page
from evomesh.tools import workspace_tools


def reader(root, raw, kind):
    file = root / "fixture.py"
    file.write_bytes(raw)
    if kind == "workspace":
        tool = next(item for item in workspace_tools(root) if item.name == "search_files")
        return lambda query, **kw: json.loads(tool.invoke(json.dumps({"query": query, **kw})))
    git(root, "init", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-m", "Synthetic case search")
    base = revision(root)
    file.write_text("Uncommitted text must not affect pinned search")
    return lambda query, **kw: search_source_page(root, base, ["fixture.py"], query, **kw)


@pytest.mark.parametrize("kind", ["workspace", "source"])
@pytest.mark.parametrize("case_sensitive", [True, False])
def test_case_search_preserves_literal_matches_original_text_and_offsets(
    tmp_path, kind, case_sensitive
):
    lines = ["Needle.*", "İ你" * 300 + "nEEdle.*", "needleZZ", "NEEDLE.*"]
    raw = ("\r\n".join(lines) + "\r\n").encode()
    read = reader(tmp_path, raw, kind)
    assert [m["line"] for m in read("Needle.*")["matches"]] == [1]
    cursor, matches = {}, []
    while cursor is not None:
        page = read("Needle.*", case_sensitive=case_sensitive, limit=1, **cursor)
        assert len(json.dumps(page, ensure_ascii=False)) <= 18000
        matches.extend(page["matches"])
        cursor = (
            page["next_cursor"]
            if kind == "source"
            else {"offset": page["next_offset"]}
            if page["next_offset"] is not None
            else None
        )
    assert [m["line"] for m in matches] == ([1] if case_sensitive else [1, 2, 4])
    for match in matches:
        line = lines[match["line"] - 1]
        assert match["text"] in line  # Original case, never a folded/expanded copy.
        if match["line"] == 2:
            assert match["column"] == 601
        if kind == "workspace":
            assert match["sha256"] == hashlib.sha256(raw).hexdigest()
            assert line[match.get("text_offset", 0) :].startswith(match["text"])
        else:
            assert raw.decode()[match["offset"] :].startswith(match["text"])


@pytest.mark.parametrize("kind", ["workspace", "source"])
def test_unicode_case_matching_is_not_multicharacter_folding(tmp_path, kind):
    read = reader(tmp_path, "CAFÉ\nStraße\n".encode(), kind)
    assert read("café")["matches"] == []
    assert read("café", case_sensitive=False)["matches"][0]["text"] == "CAFÉ"
    assert read("strasse", case_sensitive=False)["matches"] == []


@pytest.mark.parametrize("kind", ["workspace", "source"])
@pytest.mark.parametrize("value", ["false", 0, None])
def test_case_matching_requires_boolean(tmp_path, kind, value):
    read = reader(tmp_path, b"needle\n", kind)
    with pytest.raises((ValueError, ValidationError)):
        read("needle", case_sensitive=value)

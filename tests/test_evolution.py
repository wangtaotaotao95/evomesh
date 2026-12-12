import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import update

from evomesh.evolution import (
    Integrator,
    git,
    make_change,
    make_edit_change,
    revision,
    source_file,
    submit,
)
from evomesh.store import proposals


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-b", "main")
    (path / "SOUL.md").write_text("Be helpful.\n")
    (path / "tool.py").write_text("def answer():\n    return 1\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "Initial")
    return path


def proposal(store, repo, project, path="SOUL.md", content="Be helpful and precise.\n"):
    base = revision(repo)
    return submit(
        store,
        repo,
        project=project,
        instance="instance-a",
        target="code",
        rationale="Reduce observed friction",
        base=base,
        changes=[make_change(repo, base, path, content)],
    )


def worker(store, repo, project, code="print('validated')", **kwargs):
    return Integrator(store, repo, project, [[sys.executable, "-c", code]], **kwargs)


def test_integrates_in_separate_branch(store, repo, project):
    before = revision(repo)
    identifier = proposal(store, repo, project)
    result = worker(store, repo, project).once()
    assert result["status"] == "integrated"
    assert revision(repo) == before
    assert (repo / "SOUL.md").read_text() == "Be helpful.\n"
    assert source_file(repo, result["commit"], "SOUL.md") == b"Be helpful and precise.\n"
    assert identifier in git(repo, "log", "evolution/main", "-1", "--format=%B")
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize(
    "name", ["routes/[slug]/page.py", "literal*.py", ":(literal)tool.py", ":(exclude)*.py"]
)
@pytest.mark.parametrize("operation", ["create", "replace", "delete"])
def test_integration_stages_literal_paths(store, repo, project, name, operation):
    original, replacement = "# synthetic original\n", "# synthetic replacement\n"
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if operation != "create":
        target.write_text(original)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "Synthetic literal path")
    base = revision(repo)
    content = None if operation == "delete" else replacement
    identifier = proposal(store, repo, project, path=name, content=content)
    # A live checkout's unrelated user edit must never enter candidate validation/publication.
    (repo / "tool.py").write_text("# uncommitted synthetic user edit\n")
    check = (
        "from pathlib import Path; "
        f"p = Path({name!r}); "
        + (
            "assert not p.exists(); "
            if content is None
            else f"assert p.read_text() == {content!r}; "
        )
        + "assert Path('tool.py').read_text() == 'def answer():\\n    return 1\\n'; "
        "print('LITERAL_GATE_PASSED')"
    )
    result = worker(store, repo, project, code=check).once()
    assert result["status"] == "integrated", result
    assert "LITERAL_GATE_PASSED" in result["report"]
    assert result["id"] == identifier
    assert source_file(repo, result["commit"], name) == (
        None if content is None else content.encode()
    )
    changed = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", result["commit"])
    assert changed.split("\0") == [name, ""]
    assert revision(repo) == base
    assert (repo / "tool.py").read_text() == "# uncommitted synthetic user edit\n"
    assert target.exists() is (operation != "create")
    if target.exists():
        assert target.read_text() == original
    row = next(row for row in store.list(project) if row["id"] == identifier)
    assert row["status"] == "integrated" and row["result_commit"] == result["commit"]


def test_exact_edits_use_pinned_blob_and_preserve_unrelated_bytes(repo):
    original = "# 你好\r\n" + "# padding\r\n" * 2500 + "value = 1\r\n# tail\n"
    (repo / "large.py").write_bytes(original.encode())
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Large source")
    base = revision(repo)
    (repo / "large.py").write_text("uncommitted user edit")
    change = make_edit_change(
        repo,
        base,
        "large.py",
        [
            {"old": "value = 1", "new": "value = 2"},
            {"old": "value = 2", "new": "value = 3"},
        ],
    )
    assert change["content"] == original.replace("value = 1", "value = 3")
    assert change["before_sha256"] == make_change(repo, base, "large.py", "unused")["before_sha256"]
    assert (repo / "large.py").read_text() == "uncommitted user edit"


@pytest.mark.parametrize("content", [b"x" * 100001, "你".encode() * 33334])
def test_oversized_source_is_rejected_before_reading_blob(repo, monkeypatch, content):
    (repo / "large.py").write_bytes(content)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Oversized synthetic source")
    base = revision(repo)
    original_run = subprocess.run

    def metadata_only(args, **kwargs):
        assert "cat-file" not in args and "show" not in args, "Blob must not be materialized"
        return original_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", metadata_only)
    for action in (
        lambda: source_file(repo, base, "large.py"),
        lambda: make_change(repo, base, "large.py", None),
        lambda: make_edit_change(repo, base, "large.py", [{"old": "x", "new": "y"}]),
    ):
        with pytest.raises(ValueError, match="Source file exceeds 100 KB"):
            action()


@pytest.mark.parametrize("name", ["source.py", "tab\tline\n.py", ":(glob)*.py"])
def test_source_size_boundary_reads_exact_pinned_bytes(repo, name):
    original = "你".encode() * 33333 + b"\n"
    file = repo / name
    file.write_bytes(original)
    file.chmod(0o755)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Boundary synthetic source")
    base = revision(repo)
    file.write_text("x" * 100001)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "New oversized revision")
    assert source_file(repo, base, name) == original
    with pytest.raises(ValueError, match="100 KB"):
        source_file(repo, revision(repo), name)


def test_source_metadata_still_rejects_nonregular_files(repo):
    (repo / "link").symlink_to("tool.py")
    (repo / "folder").mkdir()
    (repo / "folder" / "file.py").write_text("pass\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Synthetic nonregular paths")
    base = revision(repo)
    assert source_file(repo, base, "missing.py") is None
    for path in ("link", "folder"):
        with pytest.raises(ValueError, match="Only regular"):
            source_file(repo, base, path)


@pytest.mark.parametrize("size", [100000, 100001])
def test_full_replacement_size_checked_before_sql_and_at_integration(store, repo, project, size):
    base = revision(repo)
    changes = [make_change(repo, base, "tool.py", "#" * size)]
    arguments = dict(
        project=project, instance="test", target="code", rationale="Synthetic size boundary"
    )
    if size == 100000:
        identifier = submit(store, repo, base=base, changes=changes, **arguments)
        result = worker(store, repo, project).once()
        assert result["status"] == "integrated" and result["id"] == identifier
        assert len(source_file(repo, result["commit"], "tool.py")) == size
    else:
        with pytest.raises(ValueError, match="Changed source exceeds 100 KB"):
            submit(store, repo, base=base, changes=changes, **arguments)
        assert not store.list(project)
        # Another instance or an older client can write directly to the ledger.
        identifier = store.submit(base_commit=base, changes=changes, **arguments)
        result = worker(store, repo, project).once()
        assert result["status"] == "rejected" and result["id"] == identifier
        assert revision(repo, "evolution/main") == base
    assert revision(repo) == base
    assert (repo / "tool.py").read_text() == "def answer():\n    return 1\n"


@pytest.mark.parametrize(
    "edits",
    [
        [],
        [{"old": "missing", "new": "x"}],
        [{"old": "", "new": "x"}],
        [{"old": "Be", "new": None}],
        [{"old": "Be", "new": "Be"}],
        [{"old": "Be", "new": "\0"}],
        [{"old": "Be", "new": "x", "extra": 1}],
        [{"old": "Be", "new": "x"}] * 65,
        [{"old": "Be", "new": "x" * 100001}],
        [{"old": "Be", "new": "B"}, {"old": "missing", "new": "x"}],
    ],
)
def test_exact_edits_reject_invalid_sequences_without_writing(repo, edits):
    before = (repo / "SOUL.md").read_bytes()
    with pytest.raises(ValueError):
        make_edit_change(repo, revision(repo), "SOUL.md", edits)
    assert (repo / "SOUL.md").read_bytes() == before


def test_exact_edits_reject_overlapping_matches_and_missing_files(repo):
    (repo / "repeated.txt").write_text("aaa")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Ambiguous source")
    base = revision(repo)
    with pytest.raises(ValueError, match="exactly one"):
        make_edit_change(repo, base, "repeated.txt", [{"old": "aa", "new": "b"}])
    with pytest.raises(ValueError, match="existing"):
        make_edit_change(repo, base, "missing.py", [{"old": "x", "new": "y"}])


def test_exact_edit_proposals_still_detect_stale_source(store, repo, project):
    base = revision(repo)
    for value in (2, 3):
        submit(
            store,
            repo,
            project=project,
            instance="a",
            target="code",
            rationale="Fix answer",
            base=base,
            changes=[
                make_edit_change(
                    repo,
                    base,
                    "tool.py",
                    [
                        {"old": "return 1", "new": f"return {value}"},
                    ],
                )
            ],
        )
    integrator = worker(store, repo, project)
    assert integrator.once()["status"] == "integrated"
    assert integrator.once()["status"] == "conflict"


def test_validation_failure_never_publishes(store, repo, project):
    before = revision(repo)
    proposal(store, repo, project)
    result = worker(store, repo, project, "raise SystemExit(1)").once()
    assert result["status"] == "rejected"
    assert revision(repo, "evolution/main") == before


def test_conflicts_and_disjoint_changes(store, repo, project):
    proposal(store, repo, project)
    proposal(store, repo, project, content="Different soul\n")
    proposal(store, repo, project, "tool.py", "def answer():\n    return 2\n")
    integrator = worker(store, repo, project)
    assert integrator.once()["status"] == "integrated"
    assert integrator.once()["status"] == "conflict"
    assert integrator.once()["status"] == "integrated"


def test_recovers_commit_when_db_finish_was_lost(store, repo, project):
    identifier = proposal(store, repo, project)
    integrator = worker(store, repo, project)
    first = integrator.once()
    with store.engine.begin() as conn:
        conn.execute(
            update(proposals)
            .where(proposals.c.id == identifier)
            .values(status="validating", token="dead-worker", lease_until=time.time() - 1)
        )
    recovered = integrator.once()
    assert recovered["commit"] == first["commit"]
    assert recovered["report"] == "Recovered published commit"


def test_two_integrators_retry_after_ref_race(store, repo, project):
    proposal(store, repo, project)
    proposal(store, repo, project, "tool.py", "def answer():\n    return 3\n")
    integrator = worker(store, repo, project, "import time; time.sleep(0.1)")
    integrator._head()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: integrator.once(), range(2)))
    assert any(r and r["status"] == "integrated" for r in results)
    for _ in range(3):
        integrator.once()
    assert {r["status"] for r in store.list(project)} == {"integrated"}
    head = revision(repo, "evolution/main")
    assert source_file(repo, head, "tool.py") == b"def answer():\n    return 3\n"


@pytest.mark.parametrize("path", ["../outside", "/tmp/escape", ".git/config", ".env", "a/../b"])
def test_rejects_invalid_paths(store, repo, project, path):
    with pytest.raises(ValueError):
        proposal(store, repo, project, path)


def test_rejects_symlink_parent(store, repo, project):
    (repo / "link").symlink_to(repo.parent, target_is_directory=True)
    git(repo, "add", "link")
    git(repo, "commit", "-m", "Add symlink")
    proposal(store, repo, project, "link/escape", "bad")
    assert worker(store, repo, project).once()["status"] == "rejected"
    assert not (repo.parent / "escape").exists()


def test_add_delete_and_validation_mutation(store, repo, project):
    base = revision(repo)
    submit(
        store,
        repo,
        project=project,
        instance="a",
        target="tool",
        rationale="Replace tool",
        changes=[
            make_change(repo, base, "tool.py", None),
            make_change(repo, base, "tools/new.py", "print(2)\n"),
        ],
    )
    result = worker(store, repo, project).once()
    assert result["status"] == "integrated"
    assert source_file(repo, result["commit"], "tool.py") is None
    assert source_file(repo, result["commit"], "tools/new.py") == b"print(2)\n"
    proposal(store, repo, project)
    result = worker(
        store, repo, project, "from pathlib import Path; Path('SOUL.md').write_text('tampered')"
    ).once()
    assert result["status"] == "rejected"


def test_timeout_and_checked_out_branch(store, repo, project):
    proposal(store, repo, project)
    result = worker(store, repo, project, "import time; time.sleep(5)", timeout=0.05).once()
    assert result["status"] == "rejected"
    with pytest.raises(ValueError, match="checked out"):
        worker(store, repo, project, branch="main").once()


@pytest.mark.parametrize("ending", ["time.sleep(30)", "os._exit(7)"])
def test_python_validation_keeps_unflushed_diagnostics(store, repo, project, ending):
    (repo / "check.py").write_text(
        "import os, sys, time\n"
        "print('SYNTHETIC_PROGRESS', end='')\n"
        "sys.stderr.write('SYNTHETIC_DETAIL')\n" + ending + "\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Synthetic validation script")
    before = revision(repo)
    identifier = proposal(store, repo, project)
    result = Integrator(
        store,
        repo,
        project,
        [[sys.executable, "check.py"], [sys.executable, "-c", "print('MUST_NOT_RUN')"]],
        timeout=1,
    ).once()
    assert result["status"] == "rejected" and result["commit"] is None
    # Markers occur only in captured output, not the command argv printed in reports.
    assert "SYNTHETIC_PROGRESSSYNTHETIC_DETAIL" in result["report"]
    assert "MUST_NOT_RUN" not in result["report"]
    if "sleep" in ending:
        assert "captured 34 bytes before deadline" in result["report"]
    row = next(row for row in store.list(project) if row["id"] == identifier)
    assert row["report"] == result["report"] and row["result_commit"] is None
    assert revision(repo, "evolution/main") == before
    assert revision(repo) == before
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_timeout_report_keeps_prior_checks_and_bounded_partial_output(store, repo, project):
    identifier = proposal(store, repo, project)
    before = revision(repo)
    result = Integrator(
        store,
        repo,
        project,
        [
            [sys.executable, "-c", "print('FIRST_GATE_PASSED')"],
            [
                sys.executable,
                "-c",
                "import os, time; os.write(1, b'x' * 100000); "
                "os.write(2, b'WAITING_FOR_FIXTURE'); time.sleep(30)",
            ],
            [sys.executable, "-c", "print('LATER_GATE_MUST_NOT_RUN')"],
        ],
        timeout=1,
    ).once()
    report = result["report"]
    assert result["id"] == identifier and result["status"] == "rejected"
    assert result["commit"] is None
    assert "FIRST_GATE_PASSED\n" in report and "WAITING_FOR_FIXTURE\n" in report
    assert "LATER_GATE_MUST_NOT_RUN" not in report
    assert "Output truncated: 100019 bytes" in report
    assert "Validation timed out after 1s; captured 100019 bytes before deadline" in report
    assert "output may be incomplete" in report and len(report) < 9000
    assert store.list(project)[0]["report"] == report
    assert revision(repo, "evolution/main") == revision(repo) == before
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_candidate_code_is_imported_and_credentials_removed(store, repo, project, monkeypatch):
    monkeypatch.setenv("EVOMESH_API_KEY", "test-secret")
    proposal(store, repo, project, "src/candidate.py", "VALUE = 42\n")
    result = worker(
        store,
        repo,
        project,
        "import candidate, os; assert candidate.VALUE == 42; "
        "assert 'EVOMESH_API_KEY' not in os.environ",
    ).once()
    assert result["status"] == "integrated"


@pytest.mark.parametrize("exit_code", [0, 1])
def test_validation_large_output_is_bounded_and_preserves_gate_result(
    store, repo, project, monkeypatch, exit_code
):
    import tracemalloc

    def no_spool(*args, **kwargs):
        pytest.fail("Validation output must not be spooled to disk")

    monkeypatch.setattr("evomesh.evolution.tempfile.TemporaryFile", no_spool)
    proposal(store, repo, project)
    before = revision(repo)
    code = (
        "import os\nfor _ in range(100): os.write(1, b'x' * 65536)\n"
        f"os.write(2, b'GATE_TAIL\\n'); raise SystemExit({exit_code})"
    )
    tracemalloc.start()
    try:
        result = worker(store, repo, project, code).once()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 3_000_000  # Less than half the 6.5 MB emitted by the candidate.
    assert result["status"] == ("integrated" if exit_code == 0 else "rejected")
    assert "Output truncated: 6553610 bytes" in result["report"]
    assert result["report"].endswith("GATE_TAIL\n")
    assert len(result["report"]) < 9000
    assert store.list(project)[0]["report"] == result["report"]
    if exit_code:
        assert revision(repo, "evolution/main") == before
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


@pytest.mark.parametrize("output_mode", ["quiet", "noisy", "closed"])
def test_lost_lease_interrupts_validation_without_stale_finish_or_publication(
    store, repo, project, monkeypatch, tmp_path, output_mode
):
    import subprocess

    from evomesh.store import LeaseLost

    identifier = proposal(store, repo, project)
    before = revision(repo)
    ready, later = tmp_path / "ready", tmp_path / "later"
    body = {
        "quiet": "time.sleep(30)",
        "noisy": "while True: os.write(1, b'x' * 65536)",
        "closed": "os.close(1); os.close(2); time.sleep(30)",
    }[output_mode]
    code = (
        "import os, time; from pathlib import Path\n"
        f"Path({str(ready)!r}).write_text(str(os.getpid()))\n" + body
    )
    integrator = worker(store, repo, project, code, lease_seconds=3, timeout=8)
    integrator.checks.append(
        [
            sys.executable,
            "-c",
            f"from pathlib import Path; Path({str(later)!r}).touch()",
        ]
    )
    real_popen, children = subprocess.Popen, []

    def tracked_popen(command, **kwargs):
        process = real_popen(command, **kwargs)
        if command[0] == sys.executable:
            children.append(process)
        return process

    def lose_lease(*args):
        # A new owner has taken the claim; the old worker must not finish it.
        with store.engine.begin() as conn:
            conn.execute(
                update(proposals)
                .where(proposals.c.id == identifier)
                .values(
                    token="replacement-worker",
                    lease_until=time.time() + 60,
                )
            )
        raise LeaseLost(identifier)

    with monkeypatch.context() as patch:
        patch.setattr("evomesh.processes.subprocess.Popen", tracked_popen)
        patch.setattr(store, "renew", lose_lease)
        started = time.monotonic()
        with pytest.raises(LeaseLost):
            integrator.once()
        assert time.monotonic() - started < 6  # Interrupt before the 8-second command timeout.
    assert ready.exists() and not later.exists()
    assert len(children) == 1 and children[0].returncode is not None
    assert children[0].stdout.closed
    assert revision(repo, "evolution/main") == before
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    row = store.list(project)[0]
    assert row["status"] == "validating" and row["token"] == "replacement-worker"
    assert row["report"] is None and row["result_commit"] is None
    # Ordinary lease expiry/reclaim remains the recovery route; no blind finish.
    with store.engine.begin() as conn:
        conn.execute(update(proposals).where(proposals.c.id == identifier).values(lease_until=0))
    assert worker(store, repo, project).once()["status"] == "integrated"
    assert store.list(project)[0]["attempts"] == 2


def test_validator_sees_candidate_loop_source(store, repo, project):
    proposal(store, repo, project, "src/loop.py", "raise RuntimeError('broken loop')\n")
    assert worker(store, repo, project, "import loop").once()["status"] == "rejected"


def test_proposal_evidence_is_atomic_and_project_scoped(store, repo, project):
    observation = store.observe(project, "worker-b", "retrieval_miss", "capability=knowledge")
    base = revision(repo)
    changes = [make_change(repo, base, "tool.py", "def answer():\n    return 3\n")]
    with pytest.raises(ValueError, match="project"):
        submit(
            store,
            repo,
            project=project,
            instance="a",
            target="tool",
            rationale="fix",
            changes=changes,
            observation_ids=[store.observe("other", "x", "feedback", "private")],
        )
    assert store.list(project) == []
    identifier = submit(
        store,
        repo,
        project=project,
        instance="a",
        target="tool",
        rationale="fix",
        changes=changes,
        observation_ids=[observation],
    )
    assert store.list(project)[0]["observation_ids"] == [observation]
    assert (
        submit(
            store,
            repo,
            project=project,
            instance="b",
            target="tool",
            rationale="same",
            changes=changes,
            observation_ids=[observation],
        )
        == identifier
    )
    assert worker(store, repo, project).once()["status"] == "integrated"


def test_behavioral_evaluation_gates_arbitrary_code_evolution(store, repo, project):
    import json

    (repo / "behavior.py").write_text('def answer():\n    return "baseline"\n')
    (repo / "eval_factory.py").write_text("""from pathlib import Path
from evomesh import AgentApp, Config
from behavior import answer
class Model:
    def complete(self, messages, tools):
        return {"role":"assistant", "content":answer()}
def create_app():
    return AgentApp(Config(database_url="sqlite:///:memory:",
                          workspace=Path("scratch"),repo=Path.cwd()), model=Model())
""")
    (repo / "eval.json").write_text(
        json.dumps(
            [
                {
                    "name": "correct-answer",
                    "prompt": "Check behavior",
                    "contains": ["improved"],
                    "max_model_calls": 1,
                    "max_tool_calls": 0,
                }
            ]
        )
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Evaluation fixtures")
    command = [
        sys.executable,
        "-m",
        "evomesh.cli",
        "evaluate",
        "eval.json",
        "--factory",
        "eval_factory:create_app",
    ]
    proposal(store, repo, project, "behavior.py", 'def answer():\n    return "still wrong"\n')
    assert Integrator(store, repo, project, [command]).once()["status"] == "rejected"
    proposal(store, repo, project, "behavior.py", 'def answer():\n    return "improved"\n')
    integrated = Integrator(store, repo, project, [command]).once()
    assert integrated["status"] == "integrated"
    assert "improved" in source_file(repo, integrated["commit"], "behavior.py").decode()
    assert (repo / "behavior.py").read_text().endswith('return "baseline"\n')

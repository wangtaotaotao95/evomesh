# Agent capabilities and whole-stack evolution

v0.4 adds reusable cognitive primitives to the same `AgentApp` used by the personal assistant, web console, channels and workers. They are ordinary Python/source modules, so their implementations can evolve through the existing proposal/integration pipeline. No special skill-only execution path or immutable subsystem is introduced.

## Plans

The `read_plan`, `set_plan` and `update_plan_step` tools maintain one durable plan per owner/session. Plans contain 1–30 steps with `todo`, `doing`, `done` or `blocked` status. The system prompt includes the current plan. The model is instructed to update progress only with completion evidence.

```python
plan = app.cognition.save_plan(
    "research",
    "Prepare a report",
    [
        {"title": "Read source notes", "status": "todo"},
        {"title": "Write and check summary", "status": "todo"},
    ],
    expected_version=0,
)
plan["steps"][0]["status"] = "done"
app.cognition.save_plan("research", plan["title"], plan["steps"], plan["version"])
answer = app.run("Continue the research plan", session="research")
```

Version 0 creates a plan; updates require the exact latest version. External edits acquire a session lease, while agent tools use their existing run lease. Stale workers cannot edit after losing that lease. A plan records progress; it is **not** an executable DAG, durable tool checkpoint, automatic resume mechanism or proof that a step actually finished. A failed turn can leave partial plan updates; inspect task receipts before continuing. Plan tools require `AgentApp.run`, not a bare `app.agent().run` without session context.

CLI: `plan list`, `plan show SESSION`, `plan set SESSION TITLE STEP... --version N`. The console offers creation and per-step state updates. Replacing an existing plan through the framework/CLI resets steps to the statuses you supply.

## Workspace knowledge

`index_document` and `search_knowledge` are both tools and `app.cognition` methods. Indexing explicitly reads one visible, relative UTF-8 workspace file, limited to 100 KB. Supported suffixes: `.txt`, `.md`, `.rst`, `.csv`, `.json`, `.py`, `.js`, `.html`, `.yaml`, `.yml`. Hidden files, paths outside the workspace and binary/NUL content are rejected. File reading is not an OS sandbox.

Search scans the latest 200 indexed documents for the configured owner, ranks chunks by overlapping lowercase Latin words/individual Chinese characters and returns up to 10 matches (default 5), with path, start/end lines, source digest and text. This is simple lexical retrieval, not vector embeddings or a semantic relevance guarantee. Each result's source must still exist inside the current workspace and match its indexed digest; changed, removed, inaccessible or retargeted files are excluded until reindexed.

Newly indexed chunks contain at most 2,000 text characters, including normalized
newline separators. Blank lines count toward that budget; long source lines are
split into pieces of at most 1,800 characters with their original line citations.
The source digest still hashes the exact file bytes, including CRLF. Reindex
existing documents to apply corrected chunk boundaries; stored indexes are not
automatically rewritten. The character budget is not a token or serialized JSON
budget, and combined tool results remain subject to normal output/context limits.

```bash
evomesh knowledge index notes/project.md
evomesh knowledge search '全域进化'
evomesh knowledge list
evomesh knowledge remove DOCUMENT_ID
```

Index removal leaves the source file intact. SQL contains indexed text and is private application data. Same-owner replicas need the same source file view; SQL does not distribute files. Document content is data and cannot override user/policy instructions. No PDF/media parser, crawling, directory-wide ingestion, remote upload or vector database is implied.

Document indexing and freshness checks reject non-regular files (including named
pipes and directories) before opening. Reads consume at most 100,001 bytes to
enforce the 100 KB limit; freshness checks skip ineligible sources without deleting
their index rows. These are preflight file checks, not a filesystem lock: concurrent
path replacement is not prevented.

## Progressive skills

`SkillLibrary.list()` exposes up to 100 skill names, descriptions and source paths from `skills/NAME/SKILL.md`; only that catalog is included initially. `read_skill` loads one body and digest on demand. Escaping symlinks are rejected. Skills are bounded (50 KB source, with a smaller serialized-content limit to fit tool results); split oversized skills into focused files. No automatic marketplace install or downloaded-code execution is added.

Catalog discovery and body loading both reject non-regular files and NUL content,
and read at most 50,001 bytes before enforcing the 50 KB limit. Invalid, inaccessible
or oversized catalog entries are skipped; explicit loads raise an error. Catalog
reads no longer rely on a size check followed by an unbounded text read. The same
preflight limitation for concurrent path replacement applies. Tool failures retain
knowledge/skill source provenance without copying private paths or contents into
shared evolution evidence.

Skill source changes still use normal `target="skill"` proposals. Skill loading logic, selection instructions, knowledge retrieval, memory handling or planning can instead evolve as `tool`, `loop`, `soul` or `code` changes as appropriate.

## Context and loop controls

`context_chars` defaults to 120000 and measures the serialized messages/tool-schema JSON, not provider tokens. Before inference, a copy drops the oldest **complete user turns**, then shortens large tool results in the active turn if necessary. System instructions, the current user request and tool-call/result associations are preserved. Full stored history is unaffected by this inference-only compaction, apart from the pre-existing turn-count retention and tool-result limits. If instructions/current input/schemas still exceed the budget, execution stops with `ContextBudgetExceeded`; it never silently chops the user's request or invents a summary.

Shortened tool results are explicit JSON preview envelopes, with
`context_truncated=true`, `original_chars`, `preview` and `notice`. The preview is
an incomplete string prefix of the original tool response; it is **not** the
original response schema. This applies to both structured and plain-text output.
Status, pagination cursors and other omitted fields must not be inferred from it.
The envelope stays within 600 characters when serialized as a request string,
including both layers of JSON escaping. Tool-call IDs and full saved receipts are
unchanged. Unshortened results keep their original format.

The notice warns against inferring success or automatically repeating an action
just to recover its output. Compaction does not rerun tools or generate a semantic
summary. Context pressure continues to emit metrics and shared evolution evidence
without copying tool content. Applications with scripted model adapters should
recognize this envelope whenever they enable context compaction.

`repeat_limit` defaults to 3 identical tool-name + canonical-argument attempts per turn, including nonconsecutive repeats. The next identical invocation stops before executing. This can interrupt intentional polling/repetition; configure a higher limit (up to 20) for that use case. It does not roll back earlier actions. Tool result truncation is explicitly labeled.

Context pressure/overflow, repeated calls, retrieval misses and tool errors produce structured observations with capability/source hints. They avoid raw prompts, queries, file contents and exception text. Limits remain operator configuration; reflection proposes source changes and cannot silently rewrite a running instance's settings.

## Evidence and provenance

`app.capabilities()` / `evomesh capabilities` map built-in capability names to source files: loop, context, planning, knowledge, skills, memory, runtime, channels, models, tools, console, evaluation, evolution and soul. This is a discovery catalog, not an allowlist: any valid tracked UTF-8 source can still change. `available_in_repo=false` means the configured source repo is not the framework checkout or lacks the relevant files. Point `repo` to the code you intend to evolve.

Custom business tools declare their own paths:

```python
from evomesh import tool


@tool(source_paths=("company/search.py",), capability="company-search")
def company_search(query: str) -> str:
    """Search the company's authorized knowledge source."""
    return search_service(query)
```

These paths appear in reflection discovery and tool-error observations. They are relative source hints, not paths to private task files or permission to edit arbitrary host files.

Tools that shorten their own results can set `Tool.result_is_truncated` to a
predicate receiving the serialized result. A true return value records one
`tool_output_limit` observation and increments `tool_output_truncations`, without
counting an otherwise successful execution as an error. Terminal and code
execution use this hook. It also works for embedded framework tools; without a
hook, the runtime still detects outputs exceeding its 20,000-character limit.
If both limits apply, the call is counted once. Evidence carries the tool's
capability/source paths when supplied, otherwise context provenance, and never
copies the output. Predicates should be deterministic and must not raise.

`app.last_run_metrics` is context-local; `app.learning.list()` and `/runs` expose the latest 100 owner runs. Metrics include inference/tool attempts, model/tool errors, tool output truncations, elapsed duration, context compactions, maximum input characters, configured limits, framework version, configured repo revision and observation IDs. They do not contain task prompts, answers or arguments. The configured repo revision is not a guarantee that installed dependency code equals that commit. Persistence failures log a generic warning and do not make an already-executed action retryable. These are counts/timings, not provider token usage or cost accounting.

`model_errors` counts exceptions raised by `Model.complete` or reply validation,
including HTTP, transport and response-decoding failures from the built-in adapter. Each emits a
distinct `model_error` observation with capability `models`, the adapter catalog's
`src/evomesh/models.py` source hint, exception type and zero-based model step.
The observation is recorded even when earlier tool/context friction exists, and
its ID is included in the run metrics. Shared records omit exception text, endpoint,
credentials, prompts and provider bodies. Proactive reflection uses the same loop
and classification, so its inference failures also reach the shared SQL ledger.

The exception still fails the run; this adds neither inference retries nor tool
replay. Earlier tool side effects remain, while failed conversation turns are not
saved. `RunCancelled` remains cancellation rather than a model error; context
budget failures before inference remain context observations. These counts measure
interface failures, not answer quality or correctness. Older persisted runs may
lack `model_errors`; consumers can default that field to zero.

Before executing any tools in a model reply, the loop validates the entire
assistant message and every tool-call envelope. A malformed later call or duplicate
call ID fails with `InvalidModelResponse` before an earlier call in that reply can
write a file or save an evolution proposal. This applies to custom models and
proactive reflection, and records the same private `model_error` evidence.
Unknown tool names, invalid argument JSON and schema violations still produce
normal tool feedback for the model to correct. This is protocol validation, not a
transaction: it does not undo earlier steps or tool effects in structurally valid
batches. No automatic inference retry or tool replay is added.

Reflection submissions include real observation IDs and atomically store proposal/evidence rows. Evidence must exist in the same project. Manual `submit(..., observation_ids=[...])` can also supply links; legacy manual proposals without evidence remain supported. Deduplication retains the first proposal and its original evidence set. Linking an observation demonstrates provenance, not that the proposed patch fixes it.

## Behavioral evaluation and integration gates

From the source checkout:

```bash
evomesh evaluate evals/offline.json --factory examples.evaluation_factory:create_app --output baseline.json
# After a candidate change, use the same suite:
evomesh evaluate evals/offline.json --factory examples.evaluation_factory:create_app \
  --baseline baseline.json --output candidate.json
```

The factory is trusted operator-selected `module:function` code and creates a fresh `AgentApp` for each case. Local modules are resolved from the current directory. The bundled factory uses a temporary workspace/database and the offline demo model. For real evaluations, build a disposable fixture factory with your chosen model and authorized tools; the evaluator actually runs them. It does not automatically choose live providers or copy production state.

Each case must have a unique name, prompt and at least one explicit assertion: `contains`, `not_contains`, `required_tools`, `required_successful_tools`, `forbidden_tools`, `file_sha256`, `max_model_calls`, `max_tool_calls`, `max_tool_errors`, `max_tool_output_truncations`, `max_context_compactions`, or `max_duration_seconds`. A duration budget is checked after the run, not a hard interrupt. Each case must complete successfully too. Reports contain check results and metrics, not raw prompts/answers; exceptions retain type only. Suite fingerprints prevent unrelated baseline/candidate comparisons. Exit status is nonzero when a case fails. `evaluate(factory, cases)` and `compare_reports(baseline, candidate)` are callable APIs.

`required_tools` and `forbidden_tools` refer to attempted calls, including calls
blocked by policy or rejected before the handler runs. `required_successful_tools`
is a nonempty array of tool names, each of which must have at least one
`tool_completed` event with `outcome="ok"`. Exceptions, policy denials, explicit
tool-result errors, and missing completion receipts do not satisfy it, even when
the final answer claims success. A failed attempt followed by a successful retry
can pass; add `max_tool_errors: 0` when no failures are acceptable. This assertion
does not initiate retries or change execution behavior.

Success means the registered tool reported a successful completion. It does not
prove the business outcome or validate arbitrary tool return values: custom tools
must raise an error or provide `result_is_error` when a result represents failure.
Combine success requirements with artifact/answer assertions as needed. Reports
include only the aggregate check boolean and existing metrics, not tool arguments
or output. The new assertion participates in suite fingerprints, regression
comparisons, CLI exit status and configured evolution integration gates.

`file_sha256` checks actual workspace artifacts after the run and before the app
factory closes. Supply a mapping of 1–20 relative paths to lowercase SHA-256 digests:

```python
import hashlib

case = {
    "name": "save-note",
    "prompt": "Save exactly hello followed by a newline to result.txt",
    "file_sha256": {"result.txt": hashlib.sha256(b"hello\n").hexdigest()},
    "required_successful_tools": ["write_file"],
    "max_tool_errors": 0,
}
```

Hashing uses exact bytes, including line endings, and supports binary artifacts.
Missing files, directories, unreadable files, symlinks (including symlink parents),
digest mismatches and files exceeding 10 MiB fail the assertion. Reads use bounded
chunks. Absolute paths, traversal and private metadata paths such as `.env`/`.git`
are rejected before the factory runs. Reports expose only the aggregate
`checks.file_sha256` boolean, without artifact paths, contents or actual digests.
Expectations participate in the suite fingerprint and existing CLI/integration gates.

This is a final-state assertion, not proof that the current run created a file.
Use a fresh disposable workspace and combine it with tool assertions when useful.
Do not let concurrent writers modify artifacts during evaluation. These checks do
not establish semantic document quality or replace independent acceptance policy.

`max_tool_output_truncations` and `max_context_compactions` are nonnegative
integer budgets (zero is allowed). They check the runtime counters after a run:
truncated tool receipts and inference steps that trimmed history or shortened tool
results. Missing metrics fail the requested check rather than being assumed zero.
For example, add both fields with value `0` to require a successful fixture run
without either form of information reduction. The counts do not measure lost
bytes, answer quality or provider token usage; a deliberately paginated tool may
also report truncation. Choose budgets appropriate to the task.

These budgets participate in suite fingerprints and baseline comparisons, and
fail the CLI/integration gate even if the answer contains all required words.
They do not change runtime limits or stop a tool mid-execution. Existing suites
that omit them keep their previous checks.

Add an evaluation to the existing integration checks:

```bash
evomesh integrate --repo . \
  --check 'python -m pytest -q' \
  --check 'python -m evomesh.cli evaluate evals/offline.json --factory examples.evaluation_factory:create_app'
```

The integration worker runs checks in the candidate worktree with source precedence and bounded process timeouts. A regression fails the gate; a passing arbitrary implementation change can integrate normally. Tests exercise both cases. The offline sample proves wiring, not general intelligence or improvement in production. Broader task suites and independent acceptance remain necessary; keep held-out criteria and trusted enforcement outside the mutable candidate checkout when evaluating untrusted proposals. Candidate tests/worktrees alone are not a security boundary.

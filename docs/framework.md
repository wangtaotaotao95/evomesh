# A framework you can run immediately

`AgentApp` is the application runtime. The CLI and HTTP server are adapters around it. `Agent` is the lower-level model/tool loop for applications that already own persistence and orchestration.

## Start from a template

After installing EvoMesh from its repository:

```bash
evomesh new my-agent --template framework
cd my-agent
python app.py
```

The generated configuration uses an offline deterministic model. Change `demo=false` and set a tool-capable `model` and `base_url` to use real inference. API keys come from `EVOMESH_API_KEY`. The package is not yet published to PyPI.

```python
from evomesh import AgentApp, Config, tool


@tool
def count_words(text: str) -> int:
    """Count whitespace-separated words."""
    return len(text.split())


with AgentApp.from_config("evomesh.toml", tools=[count_words]) as app:
    app.state.remember("tone", "Short answers, please")
    print(app.run("Count the words in my request", session="main"))
```

`@tool` derives JSON Schema from annotated scalar, list, dictionary, union/Optional and Literal parameters, including defaults. For complex schemas, construct `Tool(name, description, parameters, handler)` directly. Duplicate names are rejected. Handlers are synchronous; `await app.arun(...)` offloads the runtime for async services.

Tool arguments reject duplicate object keys (including nested objects and escaped
equivalent names), `NaN`, infinities, and numbers that overflow Python's finite
float range. These raise `evomesh.tools.InvalidToolArguments` before the handler
or `before_tool` policy hook runs. The loop gives corrective feedback and records
the failure count and source provenance, without copying private argument values
into shared evolution observations. Valid arguments still undergo the tool's
JSON Schema validation. Validation is per call: earlier calls in a batch can have
effects, and a rejected call does not roll them back. JSON numbers still use
Python's normal integer/float precision; this is not decimal arithmetic.

## Replace any layer

- **Model:** pass `model=your_adapter` or `model_factory=lambda: YourAdapter(...)`. Implement `complete(messages, tools) -> assistant_message`. Return a dict with `role="assistant"`; optional `content` and `reasoning_content` must be strings or null. Optional `tool_calls` must be a list or null; each call requires a nonempty string `id` unique within the reply, and a `function` dict with a nonempty string `name` and string `arguments`. An omitted call `type` is treated as a function for compatibility; when present it must equal `"function"`. The full reply is validated before any of its tools execute; malformed replies raise `evomesh.models.InvalidModelResponse` and record model-failure evidence. Argument JSON and tool schemas are checked during tool execution, preserving corrective feedback. A shared model instance must be thread-safe if used concurrently.
- **Tools:** pass tools, call `app.register(tool)`, or configure trusted `plugin_modules`. Each module exports `register(app)`.
- **Memory/conversation/task storage:** `app.state` uses the SQLAlchemy engine from `app.store`. Choose SQLite/MySQL through `Config.database_url`, or supply an existing `Store`.
- **Runtime behavior:** use `Agent` directly or subclass `AgentApp.agent()` to install a custom loop. Both loop and factory are ordinary evolvable Python source.
- **Persona/skills:** `SOUL.md` and `skills/*/SKILL.md` are loaded at each Agent construction from `Config.repo`.
- **Policy:** pass `before_tool=lambda name, arguments: ...`. Returning false prevents invocation. This is an application policy hook, not a durable human-approval UI.
- **Events:** pass `on_event=callback` at app construction or per `run`. Events include run/model/tool transitions; raw tool arguments and outputs are not copied into progress events. Callback errors fail the run so a failed control hook cannot be silently ignored.

Example plugin:

```python
# my_tools.py
from evomesh import tool


@tool
def slug(text: str) -> str:
    """Convert words to a lowercase slug."""
    return "-".join(text.lower().split())


def register(app):
    app.register(slug)
```

Set `plugin_modules = ["my_tools"]`; make it importable via your package or `PYTHONPATH`. Plugin modules execute trusted local code.

The built-in `ChatModel` also checks the HTTP choice's `finish_reason` before
returning a message. `length` raises `evomesh.models.ModelOutputTruncated` and
`content_filter` raises `ModelContentFiltered`; both subclass
`InvalidModelResponse`. These are explicit incomplete results according to the
[Chat Completions protocol](https://developers.openai.com/api/reference/resources/chat).
Even structurally valid tool calls in that choice do not execute, and partial
text is not accepted as a completed answer or saved conversation turn. Existing
history and earlier tool effects remain; this does not roll back earlier actions.

The runtime records distinct model-error types and source provenance without
provider content in shared observations. Evaluation fails the run's completion
check, and reflection cannot submit proposals from the rejected choice. The HTTP
adapter does not automatically retry or request continuation. Configured automatic
reflection remains a separate review, not a replay of the failed user task.
Inspect the failure and any previous effects before explicitly starting new work.

For compatibility, missing/null or other finish reasons retain message-validation
behavior; they are not proof of completeness. Custom model adapters receive no
HTTP envelope through the `Model` interface and must handle their own provider's
completion status. Normal messages continue to preserve `reasoning_content`.

## Durable sessions and memory

```python
app.run("My project is called Atlas", session="main")
# A new app/instance with the same project, owner and DB can continue:
app.run("What is my project called?", session="main")
app.state.list_sessions(query="Atlas")
app.state.forget_session("main")
app.state.remember("style", "Prefer concise answers")
app.state.recall("concise")
app.state.forget("style")
```

Completed turns, including tool-call messages/results, are saved. Failed/cancelled turns do not replace the previous completed history. Up to `history_turns` complete turns are retained; whole turns are removed so tool protocol pairs stay intact. This is bounded history, not semantic summarization or full archival retention. Search is literal substring matching, not vector or FTS ranking.

A per-session SQL lease prevents concurrent writers across instances. `SessionBusy` means the caller should retry later or use another session. Different sessions may run concurrently; they still need application-specific coordination for shared external resources or file paths.

`project + owner` scopes personal data. Shared evolution observations/proposals remain project-scoped. These are trusted-application namespaces, not a substitute for database authorization.

## Background tasks, schedules and cancellation

```python
task_id = app.submit("Draft the weekly notes", session="weekly", key="request-42")
# In an independently running worker using the same owner/project/DB:
app.work_once()
app.state.task(task_id)
app.state.task_events(task_id)
app.state.cancel_task(task_id)
app.state.retry_task(task_id)  # Explicit; inspect earlier effects first.
app.state.schedule("Review notes", interval_seconds=3600)
```

`work_once()` materializes due schedules and claims one task. A scheduler tick atomically advances the schedule and inserts its task. Missed intervals coalesce to one task instead of creating a backlog storm. The CLI `task-worker` repeats this method. A schedule alone does not keep a process alive or deliver an external notification.

States: `queued → running → succeeded/failed`; cancellation uses `cancelling → cancelled`; expired running leases become `interrupted`. Cancellation is cooperative between steps; an in-flight model/tool call may finish. Crash recovery deliberately does not replay side effects. Task submission keys are idempotent, but execution and external writes are not globally exactly-once.

Custom tools and `before_tool` hooks can raise `evomesh.agent.RunCancelled` to stop
the run immediately. This propagates through `AgentApp.run`; task workers persist
`cancelled`. The loop does not turn this control signal into correctable tool
feedback, invoke remaining tools in the batch, or make another model call.
Completed earlier effects remain; a cancelled conversation turn is not saved and
its session lease is released. Automatic post-run reflection is skipped on
cancellation even if earlier tools produced friction. Earlier observations remain
available for a later review. Returning false from `before_tool` still produces
ordinary `PermissionError` tool feedback; it does not cancel the whole run.

Cancellation observed after the last allowed tool step takes precedence over a
step-limit failure. Metrics report `cancelled`, without counting cancellation as
a tool/model error or creating false step-limit evolution evidence. A tool that
raises the signal has `tool_started` followed by `run_cancelled`, without a
`tool_completed` event for that attempt. This is cooperative control, not forced
termination or rollback of an in-flight external action.

The session save and task completion are separate transactions. After a crash, inspect saved history and task events before explicitly retrying an interrupted task. `asyncio` coroutine cancellation does not forcibly terminate the thread used by `arun`; use the task cancellation API for durable work.

## Independent proactive reviews

For independent active source reviews, use `ProactiveEvolution.run` in your managed
worker thread/process. Unlike `app.work_once()`, it does not consume user tasks or
wait for their queue to empty:

```python
from threading import Event, Thread
from evomesh.proactive import ProactiveEvolution

stop = Event()
reviewer = Thread(
    target=ProactiveEvolution(app).run,
    args=(stop,),
    kwargs={"poll_interval": 60, "on_cycle": print},
)
reviewer.start()
try:
    answer = app.run("Help with my task")
finally:
    stop.set()
    reviewer.join()  # Finish the active cycle before closing app/store.
```

This is explicit opt-in even when `config.proactive_evolution` is false. The latter
controls idle reviews inside `work_once()`. Dedicated and idle reviews share SQL
leases/cooldowns, and optional `evolution_checks` still gate integration. Use a
thread-safe model or `model_factory` for concurrent applications. See
[worker configuration and shutdown](computer-and-proactive.md).

## Named delegation

```python
from evomesh import Team

team = Team({"research": research_app, "writing": writing_app}, max_workers=2)
results = team.run({"research": "Inspect sources", "writing": "Draft an outline"})
coordinator.register(team.as_tool())
```

Each member is an `AgentApp` with its own selected model, tools, owner scope and workspace. Delegation targets are explicit names. The team bounds simultaneous jobs; avoid recursive registration or cycles. This is not a recursive autonomous planner, remote worker scheduler, or process sandbox.

## MCP

Install `.[mcp]`, then configure:

```toml
[evomesh.mcp_servers]
math = ["python", "/absolute/path/to/server.py"]
```

A persistent stdio connection exposes `math__tool_name` tools. Closing the app closes its MCP clients. Optional dependency: official MCP Python SDK v2. Tools are discovered with pagination; the model calls the advertised schemas through normal `Tool` validation. MCP resources, prompts, sampling, elicitation, remote OAuth and media presentation are not yet implemented.

Direct framework callers can set `MCPConnection(name, argv, timeout=30)` in
seconds. The value must be a finite positive integer or float (not a boolean),
and the value plus the bridge's five-second wait grace must fit Python's
`threading.TIMEOUT_MAX`. Invalid values fail before a thread or server process is
started, even when the optional MCP package is absent. Fractional seconds remain
supported. The default is unchanged. This configures protocol/read and bridge
waits, not an end-to-end hard deadline including shutdown; timing out does not
prove that a remote side effect was cancelled. No automatic replay is introduced.
Configuration failures occur before agent execution, so they do not create
run-level evolution observations; actual tool failures keep MCP source provenance.

MCP tool results marked `is_error` become `MCPToolError`, a `RuntimeError` subclass
with explicit model-facing feedback. Text blocks are preferred; structured error
content is serialized when no text is available. The agent receives bounded JSON
with `error`, `feedback`, `feedback_chars` and `feedback_truncated`, allowing a
subsequent model decision to correct arguments. An error result is not retried
automatically by the bridge; earlier external effects may still need inspection.
Text-only and structured successful result formats are unchanged, even if their
business data contains fields named `error` or `is_error`. Transport/protocol exceptions retain the
ordinary sanitized error handling.

When a successful MCP result has no `structured_content` and includes non-text
blocks (images, audio, resources or links), the text bridge raises
`MCPUnsupportedContent` instead of silently discarding them. Its bounded feedback
identifies unsupported block types and preserves available text as a partial
result; binary payloads are not included. AgentApp counts a tool error with MCP
source provenance, while captions stay in private conversation receipts only.
This means the bridge cannot present the full result, not that the remote action
failed. It does not retry the call; use a compatible client or a text representation.
When structured content exists it remains the authoritative returned value;
accompanying presentation blocks are not rendered. Remote `is_error` results still
use `MCPToolError`. This does not add multimodal model input or media rendering.

Framework tools can opt into the same feedback contract:

```python
from evomesh import ToolFeedbackError, tool


@tool(source_paths=("company/catalog.py",), capability="catalog")
def lookup(key: str) -> str:
    """Look up an authorized catalog key."""
    if key not in {"red", "blue"}:
        raise ToolFeedbackError("Choose a catalog key: red or blue.")
    return key
```

Feedback is untrusted tool data, not a new instruction source. Only include text
intended for the model: it can appear in owner-scoped saved conversations/tool
receipts. Ordinary exception strings remain hidden from the model, and the shared
evolution ledger records only type, capability and source paths. Error and output
truncation metrics still apply. Feedback keeps at most 12,000 characters and is
shortened further so the complete JSON response fits 18,000 characters including
escaping. Calling an MCP tool directly still raises a `RuntimeError` subclass;
its `.feedback` attribute exposes the original server feedback to the caller,
while its ordinary exception string stays generic.

Discovered MCP tools declare `mcp` capability and `src/evomesh/mcp.py` provenance.
This points evolution at the bridge implementation, not the external server's
source code, and does not copy raw server diagnostics into shared observations.

Server commands run under the host user. The bridge does not pass EvoMesh API keys into the subprocess; configure server-specific credentials with your own trusted launcher. Treat server output as untrusted data.

## Optional computer tools

`terminal="local"` enables bounded argv execution in the workspace with filtered environment variables. It is full host-user execution, not a sandbox. `terminal="docker"` runs in `python:3.12-slim` with no network, nonroot identity, resource limits and a read-only workspace mount. Pre-pull the image; provide a running Docker engine. The container can read mounted files but cannot modify them; the normal file tools remain the writing interface.

Both `terminal` and `execute_code` accept an optional workspace-relative `cwd` in
their invocation arguments. It must resolve to an existing directory inside the
workspace; it applies to that call only. For example,
`app.tools["execute_code"].invoke('{"code":"print(42)","cwd":"scripts"}')` runs in an
existing `scripts` subdirectory. Docker maps it under `/workspace` and keeps the
complete workspace read-only. This does not change the host process's working directory.

Their optional `stdin` argument sends UTF-8 text through a pipe and then EOF;
omitting it gives immediate EOF. For example,
`app.tools["execute_code"].invoke('{"code":"import sys; print(sys.stdin.read().upper())","stdin":"hello"}')`.
Input is limited to 50,000 characters and 100,000 encoded bytes. Both tools drain
output while writing input, using the existing timeout and cleanup behavior.
This supports one-shot data processing, not interactive sessions.

`allowed_hosts=["example.com"]` enables `read_web` for exact configured HTTPS hosts. It limits response size, rejects redirects and private-address preflight checks, and extracts text. It is not a search engine or an interactive browser. Use a network egress policy for hostile URLs or DNS; no strong SSRF sandbox is claimed.

`read_web(url, offset=0, limit=12000, expected_sha256=...)` returns `text`,
`url`, `offset`, `total_chars`, `next_offset` and `sha256`. The original `text`
field remains, but long pages now require following `next_offset` rather than
receiving a silently cut prefix. Pass the same URL and returned digest on each
continuation. Offsets count characters in the extracted text, not response bytes.
Each call refetches up to 1 MB; there is no persistent page cache. The digest
covers the complete extracted text. If it changes, `WebPageChanged` supplies a
model-facing instruction to restart at offset zero without the old digest.
Omitting `expected_sha256` opts out of snapshot checking.

Only HTML is passed through text extraction; plain text and JSON preserve their
decoded contents, including whitespace and literal markup. Each serialized page
fits 18,000 characters (including JSON escaping), so `next_offset` may advance by
less than `limit`. An empty page returns `text=""` and `next_offset=null`.
Normal pagination is not a truncation failure. Read failures and stale snapshots
produce source-linked `web` observations without copying URLs, page text or
digests into the shared evolution ledger. Private conversation history can still
contain the requested URL and returned page text.

Set `include_links=true` to retain HTML anchor destinations alongside their labels:

```json
{"url":"https://example.com/guide","include_links":true,"limit":6000}
```

Extraction adds `[Link: https://...]` lines, resolving relative destinations against
the requested URL or the first valid HTTPS `base href` encountered. Only HTTPS
destinations without credentials, with default/443 ports and at most 8192
characters are included; other anchors retain their text labels. The extractor
is a static HTML reader, not a browser DOM. It does not execute JavaScript or
fetch destinations. Plain text and JSON remain unchanged.

The result echoes `include_links`; keep it unchanged on every continuation, along
with the URL and expected digest. Link destinations participate in the extracted
text hash, so a changed target invalidates a snapshot even if its label is the
same. All text and link lines share the existing JSON-safe character pagination.
Extracted HTML is capped at 1,000,000 characters, including expanded links, in
addition to the 1 MB response limit. Excessive expansion fails explicitly.

Discovered links are untrusted page data, not permission to visit another host.
Cross-host links can be returned, but any follow-up read still requires its host
in `allowed_hosts` and passes the existing HTTPS/address checks. The option is
off by default and does not change ordinary text extraction or authorize actions
described by page content.

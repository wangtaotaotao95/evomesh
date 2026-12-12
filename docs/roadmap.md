# Roadmap

## v0.1 — shared whole-stack evolution

- [x] Assistant CLI, soul/skill loading and extensible tool loop
- [x] SQLite/MySQL observations and proposals
- [x] Source reflection; skill/tool/soul/loop/code changes
- [x] Periodic integration, validation, conflict detection and crash recovery
- [x] Explicit version adoption and offline evolution demo

## v0.2 — assistant and framework use one runtime

- [x] `AgentApp`, typed tool decorators, plugins and ready-to-run project templates
- [x] Owner-scoped memory and bounded persistent conversations/search
- [x] Durable task queue, progress events, cancellation and explicit retry
- [x] Multi-worker interval scheduler with atomic task enqueueing
- [x] Task/session/memory/schedule HTTP APIs and CLI commands
- [x] Named delegation, bounded team parallelism, async bridge and policy hooks
- [x] Optional local/Docker terminal, allowlisted web text retrieval
- [x] Persistent MCP v2 stdio tool discovery/calls
- [x] Real database/MCP/Docker verification in CI

## v0.3 — channels and web console

- [x] Feishu/Lark encrypted events, DingTalk signed callbacks, Telegram secret webhooks
- [x] Text replies, explicit sender/group allowlists and environment-only credentials
- [x] Atomic channel receipt/task enqueue; SQL reply claims and manual uncertainty recovery
- [x] Bundled responsive console: overview/chat/tasks/memory/schedules/channels/evolution
- [x] One-command console with embedded worker; reusable server/custom channel adapter APIs
- [x] Protocol fixtures, HTTP end-to-end tests and browser flow verification

## v0.4 — plans, knowledge and evidence-driven evolution

- [x] Owner/session plans with versions and session-lease fencing
- [x] Bounded workspace text indexing and cited lexical retrieval with freshness checks
- [x] Skill catalog and on-demand skill body loading
- [x] Character context budgeting, whole-turn preservation and duplicate-call limits
- [x] Private run metrics and whole-stack capability/source discovery
- [x] Custom tool source provenance and atomic proposal-observation evidence links
- [x] Behavioral evaluation, suite fingerprint/baseline comparison and integration gate tests
- [x] Console plans/knowledge/skills, runtime metrics and source catalog

## Next: richer assistant surfaces without splitting the framework

- [ ] Persistent interactive browser worker and takeover
- [ ] Durable review/approval flow, pause/resume checkpoints and executable task graphs
- [ ] Token streaming and AG-UI adapter, richer personal activity UI
- [ ] More provider/channel connectors and OAuth onboarding
- [ ] Document/PDF/media workflows and personal service adapters
- [ ] Skill marketplace/installation, semantic recall and model-generated context compression

## Next: prove and deploy useful evolution

- [ ] Task replay and held-out success/cost/latency evaluation
- [ ] Observation lifecycle, proposal evidence and acceptance scoring
- [ ] Strong isolated candidate validation and independent acceptance policy
- [ ] Semantic/three-way conflict resolution
- [ ] Release registry, canary rollout and rollback
- [ ] General schema migrations, remote Git publication coordination

Use [the capability alignment matrix](alignment.md) to distinguish implemented primitives from full product parity. A merged patch is not automatically a measured improvement.

## v0.5 — computer tools and proactive evolution

- [x] Per-task Chromium: open, snapshot, click, fill, back, screenshot
- [x] Native browser select controls by label/value and element-scoped keyboard actions
- [x] Browser element-state waits for asynchronous results, with timeout evidence and fresh snapshots
- [x] Python/local JavaScript execute_code with terminal isolation and timeout
- [x] JSON-safe execution output tails and source-linked truncation evidence/metrics
- [x] Bounded pipe capture without output spool files; deadline and descendant cleanup
- [x] Literal file search with line evidence and exact-match editing
- [x] Bounded search pagination, single-file scopes and explicit scan-limit evidence
- [x] Bounded workspace file pages with SHA-256 consistency checks and evolution provenance
- [x] Idle, project-wide proactive source review without requiring runtime errors
- [x] Source findings, bounded proposals, SQL lease/cooldown, optional gated integration
- [x] Real Chromium fixture test and multi-instance review regression tests
- [x] Paginated reflection source reads and independent bounded evolution step budget
- [x] Exact source-edit proposals compiled against pinned Git blobs, preserving untouched content
- [ ] Cross-turn browser profiles and interactive takeover
- [ ] Persistent code kernels and programmatic tool composition
- [x] Dedicated review worker to avoid idle-worker scheduling delays under sustained load
- [x] Preserve saved proposal receipts when reflection or integration subsequently fails
- [x] Bounded review summaries, frozen evidence pages and previous validation feedback
- [x] Bounded validation output and active check interruption after detected SQL lease loss
- [x] Bounded model-facing MCP failure feedback and bridge provenance; reusable framework tool errors
- [x] JSON-safe web text pagination, extracted-text snapshot checks and source-linked read failures
- [x] Pinned source catalog pagination and literal prefix filtering for whole-repository review
- [x] Retain bounded partial validation output after timeouts for evidence-based correction
- [x] Preserve workspace line endings during exact edits; reject overlap and stale read snapshots
- [x] Actual workspace artifact digest assertions in behavioral evaluation and integration gates
- [x] Explicit JSON-safe tool previews under context pressure, preserving complete saved receipts
- [x] Partial terminal/code timeout diagnostics for corrective reasoning, with private evolution evidence
- [x] Complete paginated workspace directory discovery with listing-change detection and provenance
- [x] Search previews centered on actual long-line matches, with Unicode character coordinates
- [x] Reject invalid execution deadlines and evolution leases before work; clean up invalid capture calls
- [x] JSON-safe browser snapshots with explicit clipping evidence and selector-scoped recovery
- [x] Check pinned Git blob sizes before source reads; enforce the same per-file bound at proposal and integration gates
- [x] Paginated literal source search at the pinned review revision, with read offsets and inspection-gated evidence
- [x] Per-call workspace-relative execution directories for Terminal and execute_code, including read-only Docker mapping
- [x] Bounded UTF-8 stdin for Terminal and execute_code with concurrent pipe I/O, EOF, timeout cleanup and private evolution evidence
- [x] Idempotent browser checkbox state setting and native radio selection with bounded snapshots and source-linked failures
- [x] Exclusive new-file creation and snapshot-checked full writes, rejecting special destinations with private source-linked error evidence
- [x] Distinct model-failure metrics and adapter-source evidence, retained alongside earlier tool/context friction during runs and reflection
- [x] Validate complete assistant/tool-call envelopes before batch execution, preventing partial actions from malformed replies and recording model-source evolution evidence
- [x] Selector-based browser hover for menus/tooltips, with fresh snapshots, normal actionability checks and private source-linked failure evidence
- [x] Propagate cooperative tool/policy cancellation through SQL tasks without further tool calls, automatic reflection or false error/step-limit evolution evidence
- [x] Bounded regular-file reads for knowledge indexing/freshness and skill discovery/loading, with private source-linked tool failures
- [x] Evaluation budgets for tool-output truncation and context compaction, with regression comparison and candidate integration gates
- [x] Validate MCP deadlines and platform thread-wait limits before starting background threads or server processes
- [x] Explicit bounded MCP feedback for unsupported non-text results, retaining captions and private source-linked evidence without replaying remote actions
- [x] Workspace search hits carry exact-byte source digests for version-checked follow-up reads and edits
- [x] Reject ambiguous duplicate keys and non-finite tool arguments before handlers/policy hooks, with corrective feedback and private source-linked evolution evidence
- [x] Element-targeted bounded vertical browser scrolling for pages and lazy-loaded nested feeds, with private source-linked failure evidence
- [x] Per-review source read coverage gates existing-file replacement/deletion, with corrective feedback, atomic proposal rejection and versioned integration tests
- [x] Evaluation requires named tools to complete successfully, distinguishing failed attempts from recovery and gating candidate integration
- [x] Optional resolved HTTPS links in web text pages, with bounded extraction, snapshot consistency and private source-linked change evidence
- [x] Single-file sequential batch edits validate all matches and sizes before writing, with snapshot checks and private source-linked failure evidence
- [x] Reject provider-declared truncated/filtered completions before tool execution or proposal submission, preserving prior effects/history and distinct model-source evidence
- [x] Unbuffered Python execution preserves pre-timeout and abrupt-exit diagnostics in local/Docker tools, with private source-linked feedback
- [x] Knowledge chunk budgets include newline separators, bounding blank-heavy retrieval without quadratic size scans while retaining source digests and line citations
- [x] Optional workspace path-pattern filtering before file-search reads/quotas, with stable pagination semantics, source digests and private source-linked recovery evidence
- [x] Browser waits can require visible status text under a shared deadline, with real Chromium checks and private source-linked timeout evidence
- [x] Literal proposal-path staging through integration, preventing Git pathspec interpretation from omitting valid source changes or falsely marking them integrated
- [x] Optional Unicode case-insensitive literal search for workspace tools and pinned evolution sources, preserving original coordinates, read gates and versioned integration evidence
- [x] Unbuffered Python validation diagnostics survive timeouts and abrupt exits in bounded SQL reports without publishing failed candidates
- [x] Explicit current-page browser reload in the existing task context, with bounded fresh snapshots, navigation timeout and private source-linked failure evidence

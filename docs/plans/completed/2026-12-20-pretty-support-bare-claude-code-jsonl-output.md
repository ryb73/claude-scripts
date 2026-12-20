# Plan: `claude-pretty` accepts raw `claude -p` stream-json

## Context
The gulk-py plan (rybot workflow, #72) wants `claude-pretty` to render the output of `claude -p --output-format stream-json --verbose`. Today it only accepts the `claude-plan` envelope: `{"query", "type": "<SDK class name>", "message": {...}}`. The CLI emits `{"type": "system"|"assistant"|"user"|"result", ...}`, so `parse_record` fails every line with `unknown record type 'system'`.

Only Part 1 of that plan belongs in this repo. Part 2 (workflow edits, artifact upload, submodule bump) is gulk-py's job. The changes below adapt Part 1.

## Key adaptation: reuse the SDK's parser, don't hand-write an adapter
gulk-py's plan proposed a new `cli_stream.py` that maps each CLI shape to SDK dataclasses. The installed SDK already does this: `claude_agent_sdk._internal.message_parser.parse_message(dict) -> Message | None`. It's what the SDK uses on the CLI's own stdout. It covers `user`, `assistant`, `system` (including the task_* subtypes), `result` and `stream_event`. It returns the same dataclasses that `render_message_pretty` already consumes. This removes most of the planned code, and the `extra="forbid"` worry doesn't apply: that only affects the envelope path in `parsing.py`.

Tradeoff: `_internal` is a private module, so it can break on an SDK upgrade. Mitigations:
- Isolate the import in one small function.
- Add a golden test on a real CLI capture. It fails loudly if the SDK moves the function or changes the shapes. This matches how `test_golden.py` already guards the envelope contract.

### Why the envelope path can't use `parse_message` as-is
`parse_message` reads the CLI wire shape: `data["message"]["content"]`, blocks tagged `"text"`/`"tool_use"`, and the wire's field names. The envelope holds the already-parsed dataclasses, serialized by `_to_jsonable`. That flattens `message.content` into top-level fields and tags blocks with class names (`TextBlock`, `ToolUseBlock`). The two are different shapes, and `parse_message` raises `KeyError` or `MessageParseError` on the envelope. The existing `_revive` plus pydantic path is the right inverse of `_to_jsonable`, so it stays. Converting the old fixtures isn't worth it.

**Optional follow-up, not in this change:** `claude-plan` could write the wire dicts instead of the dataclasses, if the SDK exposed them. It doesn't: `query()` yields only parsed `Message`s, and only `SystemMessage.data` keeps the raw dict. So the envelope stays as the plan-side format and `parse_message` handles only the CLI side. The two formats then differ in origin and the code deals with them separately. That is a modest cost, and it avoids rewriting the serializer and invalidating existing fixtures.

## Changes

### 1. `src/claude_scripts/parsing.py`
- Add `parse_cli_record(record: object) -> object | None`, which wraps `parse_message`.
  - Reject non-dict input with `RecordError`.
  - Convert the SDK's `MessageParseError` to `RecordError`, so `render_lines` keeps its single `ValueError` handler.
  - `None` (unknown future message type) means skip silently.
- Add `detect_format(record) -> Literal["envelope", "cli"]`. A record is an envelope if it has a top-level `query` key or its `type` is an SDK class name (`AssistantMessage`, ...). Any other string `type` (`assistant`, `rate_limit_event`, ...) is CLI. Non-dicts are treated as envelope, so the existing error text is unchanged.
  - *Deviation from the first draft:* the draft matched `type` against a fixed list of lowercase CLI types. That would have missed types like `rate_limit_event` and `conversation_reset`, and would have had to track every new SDK type.
- `parse_cli_record` also rejects records that have a `query` key, so an envelope line is never silently skipped as an "unknown type".
- The `tool_use_result` string quirk needed no handling on the CLI path. The real fixture parses fine.

### 2. `src/claude_scripts/pretty.py`
- In `render_lines`, pick the parser per line with `detect_format`. Per-line detection means mixed input works.
- No `--format` flag: auto-detection is the only behavior, so the gulk-py workflow needs no flag.
- Failure behavior stays the same: non-JSON lines go to stderr, bad records are echoed to stdout, and the exit code is 1.

### 3. `src/claude_scripts/rendering.py`
Event types that only exist in CLI output used to fall through to `str(message)`. They now get a one-line summary:
- `RateLimitEvent`: `Rate limit: allowed/five_hour`.
- `HookEventMessage`: `Hook: <subtype>/<hook event>`.
- `ConversationResetMessage`: `Conversation reset`.
- `system` subtype `vcs_state_changed`: `⎇ push`.
- `system` subtype `code_change_published`: `⎇ created <url>`.
- `StreamEvent` (partial-message deltas) still falls through. The workflow doesn't pass `--include-partial-messages`, so it isn't seen in practice.

Ruff's `C901` and `PLR0912` are disabled in `ruff.toml`. `render_message_pretty` is a flat `match` and splitting it only to satisfy the counters made it harder to read.

### 4. Fixture and tests
- **Fixture:** `tests/fixtures/cli-stream-run.jsonl`. A real capture from a gulk-py rybot run, supplied by the user (32 lines: init, tool use and results, two subagent tasks, `vcs_state_changed`, `code_change_published` and a result).
- **`tests/test_golden.py`:** add `cli-stream-run.jsonl` to the parametrized list and regenerate the snapshot (`uv run pytest --snapshot-update`). The existing three snapshots are unchanged.
- **`tests/test_cli_format.py`** (new): `detect_format` cases; `parse_cli_record` error wrapping and unknown-type skipping; a mixed envelope and CLI stream; a rate-limit event summary; a malformed CLI record failing with exit 1.

### 5. Docs
- README is empty, so no README change.
- Moved this plan to `docs/plans/completed/`, as with earlier plans.

## Out of scope (belongs to gulk-py)
The `agent()` tee-and-prettify change, the `agent-transcripts` artifact, the `plan-transcript` reference grep, and the submodule bump. Those need the commit from this change first.

## Verification
- `uv run pytest`, plus `uv run ruff check` and `uv run pyrefly check`, since the repo uses strict typing.
- `uv run claude-pretty tests/fixtures/cli-stream-run.jsonl` gives readable output with exit 0.
- `uv run claude-pretty tests/fixtures/plan-run.jsonl` is unchanged (the golden tests cover this).
- Pipe check: `cat tests/fixtures/cli-stream-run.jsonl | uv run claude-pretty` behaves the same as the file argument.

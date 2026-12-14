# Extract `--pretty` into a standalone JSONL renderer

## Context

`claude-plan` streams SDK messages and prints either JSONL (default, via
`serialize_message`) or a human-readable rendering (`--pretty`, via
`render_message_pretty`). The two paths are independent: the pretty path matches
on live SDK dataclasses and never touches the JSONL. That means a saved run
(`claude-plan-output.jsonl`) can't be re-read in pretty form, and the renderer
can only ever run live.

`docs/plans/serialize-to-jsonl.md` explicitly deferred this split and declared
the JSONL envelope the stable contract the renderer would read. This plan does
the split: a standalone `claude-pretty` script that takes a JSONL file and
prints the prettified version, and `claude-plan --pretty` is removed. `claude-plan`
only emits JSONL; `claude-pretty` is the one and only renderer
(`claude-plan ... | claude-pretty` replaces the live flag).

Because the JSONL is a contract between two tools, the reader validates it
against the SDK's own dataclasses (via pydantic) rather than sniffing dicts, so
a breaking upstream change surfaces as a loud error instead of silent
misrendering.

### Blocker found during exploration

The current JSONL is **not** sufficient to render from. `serialize_message` uses
`dataclasses.asdict`, which drops class identity, and content blocks carry no
`type` field:

```json
{"content": [{"text": "hello"}, {"id": "toolu_01", "name": "Agent", "input": {...}}]}
```

Message type survives in the envelope (`"type": "AssistantMessage"`), but block
type does not. Key-sniffing almost works and then doesn't: `ToolUseBlock` and
`ServerToolUseBlock` have identical fields (`id`, `name`, `input`), as do
`ToolResultBlock` and `ServerToolResultBlock` (`tool_use_id`, `content`). So the
format needs an additive fix first.

## Approach

Tag nested dataclasses on the way out, validate them back into SDK dataclasses
on the way in, render those with the existing class-based renderer, and drop the
live `--pretty` path.

### 1. `src/claude_scripts/serialization.py` — tag nested dataclasses

Replace `dataclasses.asdict(message)` with a local recursive `_to_jsonable` that
emits `{"type": <ClassName>, **fields}` for every dataclass it walks, recursing
through lists and dicts. Keep `json.dumps(..., default=repr)` as the final
fallback for non-JSON-native leaves (the existing repr-fallback test must keep
passing).

This is additive: the envelope keys (`query`, `type`, `message`) are unchanged,
and the message payload gains a redundant-but-harmless `type` mirroring the
envelope. Update the two affected assertions in `tests/test_serialization.py`
(the `content` equality check now includes `"type": "TextBlock"` /
`"type": "ToolUseBlock"`).

### 2. `src/claude_scripts/parsing.py` — **new**: validate records into SDK types

`parse_record(record) -> object` turns one decoded JSONL record back into the SDK
object it was serialized from, using pydantic (added with `uv add pydantic`).
This keeps a single schema — the SDK's — with no mirrored models.

- **Registry:** every dataclass in `claude_agent_sdk.types`, keyed by class name.
  This is deliberately wider than the `Message` / `ContentBlock` unions: the
  writer emits `type(message).__name__`, which includes `SystemMessage`
  subclasses such as `TaskStartedMessage`, plus nested dataclasses like
  `DeferredToolUse`.
- **Bottom-up revival (`_revive`):** the SDK declares fields like `content` as
  plain unions, so pydantic can't tell `ToolUseBlock` from `ServerToolUseBlock`
  (verified in a spike: it picked the wrong one). Instead, resolve each `type`
  tag to its class ourselves, children first, then validate the parent. By then
  the parent's union holds finished instances, leaving nothing to guess.
- **Strictness:** one cached `TypeAdapter(cls | None, config=ConfigDict(extra="forbid"))`
  per class. The `| None` wrapper is required — pydantic refuses `config=` for a
  bare dataclass but applies it to nested ones when the root is a union.
  Unexpected fields, missing fields and wrong value types all raise.
- **Errors:** `RecordError(ValueError)` for structural problems (not an object,
  unknown `type`, no `message`); pydantic's `ValidationError` (also a
  `ValueError`) for field problems.
- **Known limits:** lax mode coerces some values (`"5"` → `5`) because
  `strict=True` rejects dict → dataclass in Python mode. A field that upstream
  removes but that has a default is not detected.

### 3. `src/claude_scripts/rendering.py` — unchanged

The existing `render_message_pretty` / `render_content_block` match on SDK
classes and already do what's needed; now that records are revived into SDK
objects there's nothing to rewrite. Static checking of field access against the
SDK means pyright/pyrefly flag a renamed or removed field on the next SDK
upgrade.

### 4. `src/claude_scripts/pretty.py` — new standalone script

```
claude-pretty [FILE]
```

- `FILE` defaults to `-`/stdin so it also works as `claude-plan ... | claude-pretty`.
- Read line by line and skip blank lines. For each line:
  - **Not JSON** → echoed to **stderr** (e.g. a container build preamble if the
    output of a sandboxed run is captured with it).
    Exception: a line starting with `{` that fails to decode is almost certainly
    a truncated record, so it's treated as a failure like the next case.
  - **JSON that fails `parse_record`** → error message to **stderr**, raw line to
    **stdout**, processing continues.
  - **Valid** → `render_message_pretty`.
- Exit code is `1` if any record failed validation, else `0`, so a breaking
  upstream change is noticed even when the output is piped.
- `main()` mirrors `plan.py`'s shape: `argparse` with `prog=`, `sys.exit(...)`.
  No `asyncio` — this is synchronous.

Register it in `pyproject.toml` alongside the existing entries:

```toml
[project.scripts]
claude-plan = "claude_scripts.plan:main"
claude-pretty = "claude_scripts.pretty:main"
```

### 5. `src/claude_scripts/plan.py` — remove `--pretty`

- Delete the `--pretty` argparse flag and the `pretty` parameter threaded
  through the run/print helpers; `_print_message` always does
  `print(serialize_message(message, query=query))`.
- Drop the `render_message_pretty` import.
- `src/claude_scripts/main.py` also imports `render_message_pretty`; it's a stale
  scratch file (module-level `asyncio.run`, not an entry point) — delete it.
- Grep for remaining `--pretty` / `pretty` references (`bin/claude-plan-sandboxed`,
  `Containerfile`, README/docs, tests) and remove or repoint them to
  `claude-pretty`. Anything under `docs/plans/` that describes the old flag is
  historical and can stay.

## Critical files

- `src/claude_scripts/serialization.py` — add `_to_jsonable`
- `src/claude_scripts/parsing.py` — **new**
- `src/claude_scripts/pretty.py` — **new**
- `src/claude_scripts/plan.py` — remove `--pretty`
- `src/claude_scripts/main.py` — delete
- `pyproject.toml` — new console script; `pydantic` dependency (via `uv add`)
- `tests/test_serialization.py` — updated assertions
- `tests/test_pretty.py` — **new**
- `tests/test_golden.py` + `tests/fixtures/plan-run.jsonl` + syrupy snapshot — **new**; `syrupy` dev dependency

## Verification

1. `uv run pytest` — `tests/test_pretty.py` covers: serialized messages render
   with expected output and non-JSON lines go to stderr; `ServerToolUseBlock`
   is not confused with `ToolUseBlock`; a record with an extra field and a
   record with an unknown `type` each print the raw line to stdout, an error to
   stderr, and exit `1`. Drive the CLI via `main(argv)` with a `tmp_path` JSONL
   file and `capsys`.
2. **Serialize → parse → render round trip** guards the tagging contract: real
   SDK messages through `serialize_message`, then `claude-pretty`.
   **Golden capture:** `tests/fixtures/plan-run.jsonl` is a real 157-record
   `claude-plan` run (originally untagged; migrated once by inferring block
   `type` tags from key sets). `tests/test_golden.py` asserts it parses with no
   validation failures and renders identically to its syrupy snapshot
   (`tests/__snapshots__/`; regenerate with `uv run pytest --snapshot-update`).
   Re-capture with a fresh run when the serialization format changes.
3. `make check` (pyrefly strict + ruff + pyright + pytest).
4. End-to-end: `uv run claude-plan --dangerous "<small prompt>" | uv run claude-pretty`
   renders live, and `uv run claude-plan --pretty ...` now errors as an unknown flag.

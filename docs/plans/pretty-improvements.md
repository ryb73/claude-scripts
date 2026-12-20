# Improve `claude-pretty` output (live-tail focus)

## Context
`claude-pretty` renders the JSONL stream from `claude-plan` while a run is in progress. Today the output (see `tests/__snapshots__/test_golden.ambr`) is dominated by noise: a ~2KB `init` dump, a `thinking_tokens` line per tick, `task_progress` lines, and tool results shown as opaque IDs plus raw dict reprs. Subagent messages aren't visually grouped. The goal is a quiet, scannable live tail.

Scope: noise cuts, tool correlation + nesting, tool-specific summaries (calls and results), thinking handling. Color/footer are out of scope. Stay stdlib-only (nothing here needs `rich`; if color is added later, `uv add rich`).

## Changes (`src/claude_scripts/rendering.py`; wiring in `src/claude_scripts/pretty.py`)

`render_message_pretty` is only called from `pretty.py:39` (`plan.py` does not use it), so the signature change is contained.

1. **Render state** (small dataclass created once in `render_lines`, passed to `render_message_pretty`):
   - `tool_uses: dict[str, (name, input)]`, filled on `ToolUseBlock`, so results can name their tool.
   - `tasks: dict[task_id, description]`, filled on `task_started`, so later task events can name their task.
   - `thinking_tokens: int`, the latest `estimated_tokens`.
   - Indent depth derived from `parent_tool_use_id` (parent depth + 1; top level 0); every line of a message is indented.
2. **Thinking tokens**: `thinking_tokens` SystemMessages update `state.thinking_tokens` (cumulative per block). When the `ThinkingBlock` arrives, print `Thinking... (588 tokens) <thinking text> 💭` (text always shown when available), then reset. In the snapshot the token ticks come *before* the block, so this gives one line per thought. Optional: on a TTY also redraw an in-place `Thinking... (n tokens)` line with `\r` during the ticks for live feedback.
3. **Other SystemMessages** (currently `str(message)` dumps):
   - `init` -> one line: model, cwd, permissionMode, tool count.
   - `task_started` -> `▶ <description> (<subagent_type>)`, no prompt (already shown in the `Agent` ToolUse).
   - `task_progress` -> **rendered** (token usage isn't available elsewhere live: the `Agent` ToolResult's `totalTokens` only arrives at the very end, and was `None` in the failed run in the snapshot). One compact line, indented under the agent: `⋯ <description> — <total_tokens> tokens, <tool_uses> tools, <duration>s`. It overlaps slightly with the subagent's next ToolUse (e.g. snapshot lines 26/28), so we keep it short and omit `last_tool_name`.
   - `task_notification` -> `■ <description from state.tasks>: <status> — <summary>` (fields available: `status`, `summary`, `output_file`, `tool_use_id`, `usage`). `task_updated` -> suppressed unless `patch.error` (it duplicates the notification).
   - Unknown subtypes keep the `str(message)` fallback so nothing is lost.
4. **Tool calls and results** share one dispatch, keyed by tool name. Calls render from the ToolUseBlock `input`; results render from the structured `tool_use_result` payload (the dict that currently prints as a raw repr, e.g. snapshot lines 231/238), falling back to truncated `content` if absent. Results are labelled `Tool result` (not `UserMessage`), look up the tool name via `state.tool_uses`, and the raw `tool_use_result` repr is no longer printed as its own line. Errors render as `← <Tool> ERROR`.

   | Tool | Call renders as | Result renders as |
   |---|---|---|
   | `Bash` | `$ <full command>` + `description` (no truncation) | `← Bash ok` + stdout; if more than `--max-bash-output-lines` (default 5): first/last lines + total line count. stderr shown if present, same cap |
   | `Read` | path (+ offset/limit if set) | `← Read N lines` |
   | `Edit` | path | `← Edit ok` (or error text) |
   | `Write` | path + number of lines written (from `input.content`) | `← Write ok` (or error text) |
   | `Grep` / `Glob` | pattern (+ path) | match/file count + first `--max-file-results` entries (default 5) |
   | `Agent` | description (+ `subagent_type`) | final text + duration/tokens |
   | other | existing `compact_value` | truncated `content` |

5. *(merged into 4)*
6. **Blank-line cleanup**: in the `AssistantMessage` branch, `print(render_fields([parent_tool_use_id, error, stop_reason]))` (`rendering.py:93`) prints an empty line when all three are None, causing the double blank lines after every assistant block in the snapshot (e.g. lines 6-8). Only print that trailer when non-empty; the parent id is replaced by indentation, so it only needs to show `error`/non-default `stop_reason`.
7. **Subagent prompt echo**: a subagent's opening `UserMessage` (text only, with a `parent_tool_use_id`) just repeats the `Agent` call's prompt, so it is always hidden.
8. **CLI flags** in `pretty.py` argparse (no `--verbose`; thinking text is always shown): `--max-bash-output-lines N` (default 5; Bash stdout/stderr cap), `--max-file-results N` (default 5; Grep/Glob entries). Pass them via the render state/config.

## Tests
- `tests/test_golden.py` snapshot will change substantially; regenerate (`uv run pytest --snapshot-update`) and review the diff by eye.
- Add focused cases in `tests/test_pretty.py`: result named after its tool, per-tool result summaries, subagent indentation, thinking token count and text, `task_progress` token line, output-line/result caps honoring the flags, Write line count, error marker, unknown system subtype fallback.

## Verification
- `uv run pytest`
- `uv run claude-pretty tests/fixtures/plan-run.jsonl` and confirm: no init dump, thinking lines show token counts, results name their tool, subagent lines indented, no double blank lines.
- Pipe the untracked `claude-plan-output.jsonl` through it as a real-run check (non-JSON preamble lines still go to stderr).

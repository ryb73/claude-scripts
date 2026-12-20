import argparse
import json
import sys
from pathlib import Path
from typing import TextIO

from claude_scripts.parsing import detect_format, parse_cli_record, parse_record
from claude_scripts.rendering import RenderConfig, RenderState, render_message_pretty


def render_lines(lines: TextIO, config: RenderConfig | None = None) -> int:
    """Render each JSONL record from `lines`, returning the number that failed.

    Each line may be a `claude-plan` envelope or a raw
    `claude -p --output-format stream-json` record; the format is detected
    per line.

    Lines that aren't JSON (e.g. a container build preamble) are echoed to
    stderr. Lines that look like records but can't be used -- valid JSON that
    doesn't match the SDK's types, or a `{` line that fails to decode (likely
    truncated) -- count as failures: the error goes to stderr and the raw line
    to stdout, so nothing is lost.
    """
    failures = 0
    state = RenderState(config=config or RenderConfig())
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError:
                if stripped.startswith("{"):
                    raise
                print(stripped, file=sys.stderr)
                continue
            message = (
                parse_cli_record(record)
                if detect_format(record) == "cli"
                else parse_record(record)
            )
        except ValueError as e:
            failures += 1
            print(f"claude-pretty: invalid record: {e}", file=sys.stderr)
            print(stripped)
            continue
        if message is not None:
            render_message_pretty(message, state)
    return failures


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="claude-pretty")
    parser.add_argument("file", nargs="?", default="-")
    parser.add_argument(
        "--max-bash-output-lines",
        type=int,
        default=RenderConfig.max_bash_output_lines,
        help="lines of Bash stdout/stderr to show per result (default: %(default)s)",
    )
    parser.add_argument(
        "--max-file-results",
        type=int,
        default=RenderConfig.max_file_results,
        help="Grep/Glob results to show per call (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    config = RenderConfig(
        max_bash_output_lines=args.max_bash_output_lines,
        max_file_results=args.max_file_results,
    )

    if args.file == "-":
        failures = render_lines(sys.stdin, config)
    else:
        with Path(args.file).open() as f:
            failures = render_lines(f, config)
    sys.exit(1 if failures else 0)

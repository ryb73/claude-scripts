import argparse
import json
import sys
from pathlib import Path
from typing import TextIO

from claude_scripts.parsing import parse_record
from claude_scripts.rendering import render_message_pretty


def render_lines(lines: TextIO) -> int:
    """Render each JSONL record from `lines`, returning the number that failed.

    Lines that aren't JSON (e.g. a container build preamble) are echoed to
    stderr. Lines that look like records but can't be used -- valid JSON that
    doesn't match the SDK's types, or a `{` line that fails to decode (likely
    truncated) -- count as failures: the error goes to stderr and the raw line
    to stdout, so nothing is lost.
    """
    failures = 0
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
            message = parse_record(record)
        except ValueError as e:
            failures += 1
            print(f"claude-pretty: invalid record: {e}", file=sys.stderr)
            print(stripped)
            continue
        render_message_pretty(message)
    return failures


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="claude-pretty")
    parser.add_argument("file", nargs="?", default="-")
    args = parser.parse_args(argv)

    if args.file == "-":
        failures = render_lines(sys.stdin)
    else:
        with Path(args.file).open() as f:
            failures = render_lines(f)
    sys.exit(1 if failures else 0)

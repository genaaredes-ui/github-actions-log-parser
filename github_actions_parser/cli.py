"""Command-line interface for the GitHub Actions log parser."""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from typing import Sequence

from .core import GitHubLogError, fetch_run_logs, format_json, summarize_logs


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""

    parser = argparse.ArgumentParser(
        description="Extract structured failure information from a GitHub Actions run."
    )
    parser.add_argument("run_url", help="GitHub Actions run URL")
    parser.add_argument(
        "--token",
        default=os.environ.get("GITHUB_TOKEN"),
        help="GitHub token with actions:read (or set GITHUB_TOKEN)",
    )
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        help="Write JSON to this file in addition to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code."""

    args = build_parser().parse_args(argv)
    try:
        summary = summarize_logs(args.run_url, fetch_run_logs(args.run_url, args.token))
    except GitHubLogError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    rendered = format_json(summary)
    print(rendered)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

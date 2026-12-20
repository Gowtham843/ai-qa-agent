"""CLI entry point for the Phase 1 QA pipeline."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .pipeline import run_qa


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the AI QA Agent Phase 1 pipeline.")
    parser.add_argument(
        "--diff",
        type=Path,
        help="Path to a unified diff file. If omitted, read diff text from stdin.",
    )
    parser.add_argument(
        "--acceptance-criteria",
        type=Path,
        help="Optional path to acceptance criteria text.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("qa_output"),
        help="Directory for qa_report.md and qa_result.json (default: qa_output).",
    )
    args = parser.parse_args(argv)

    if args.diff is not None:
        diff = args.diff.read_text(encoding="utf-8")
    else:
        diff = sys.stdin.read()

    acceptance = ""
    if args.acceptance_criteria is not None:
        acceptance = args.acceptance_criteria.read_text(encoding="utf-8")

    result = run_qa(diff, acceptance_criteria=acceptance, output_dir=args.output_dir)
    print(f"Wrote report to {args.output_dir / 'qa_report.md'}")
    print(f"Wrote JSON to {args.output_dir / 'qa_result.json'}")
    return 0 if result.execution.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
"""CLI for the Day 1 web engine: offline web scenarios run in headless Chromium.

Example (sample app running on port 8000):

    python -m ai_qa_agent.web_cli --url http://127.0.0.1:8000/ --allow-localhost \\
        --expect-text "Sample Shop" --selector "[data-testid=product-list]"

Writes ``web_results.json`` (see ``web_report``) and failure screenshots under ``--output-dir``.
Exit code: 0 all scenarios passed, 1 any scenario failed, 2 setup or input error.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .models import WebScenario
from .web_executor import WebExecutorUnavailable, WebRunConfig, run_web_scenarios
from .web_offline_planner import create_web_offline_plan
from .web_policy import normalize_origin
from .web_report import build_web_report, write_web_report

MAX_SCENARIO_FILE_BYTES = 256_000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic web QA scenarios.")
    parser.add_argument("--url", required=True, help="Page to test (http or https).")
    parser.add_argument(
        "--allowed-origin",
        action="append",
        default=[],
        help="Origin the browser may contact. Repeatable. Default: the origin of --url.",
    )
    parser.add_argument(
        "--allow-localhost",
        action="store_true",
        help="Permit loopback addresses (needed for a locally running app).",
    )
    parser.add_argument("--expect-title", help="Text the document title must contain.")
    parser.add_argument("--expect-text", action="append", default=[], help="Repeatable.")
    parser.add_argument(
        "--selector", action="append", default=[], help="Important element. Repeatable."
    )
    parser.add_argument(
        "--scenarios",
        type=Path,
        help="Optional JSON file with extra scenarios (validated data, never code).",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("qa_output") / "web")
    parser.add_argument("--navigation-timeout-ms", type=int, default=15_000)
    parser.add_argument("--action-timeout-ms", type=int, default=5_000)
    parser.add_argument("--scenario-timeout-ms", type=int, default=60_000)
    parser.add_argument(
        "--record-video",
        type=Path,
        metavar="DIR",
        help="Record one video of the browser tab per scenario into DIR (demo aid; off by "
        "default). Only page content is recorded.",
    )
    parser.add_argument("--slow-mo-ms", type=int, default=0,
                        help="Slow every browser operation by N ms (0 to 2000; demo aid).")
    parser.add_argument(
        "--explain-failures",
        action="store_true",
        help="After the run, ask an AI model (your own OPENROUTER_API_KEY) to explain "
        "failures in failure_explanation.md. Off by default; never changes results.",
    )
    parser.add_argument("--explain-timeout", type=float, default=45.0,
                        help="Seconds to wait for the AI explanation (5 to 120).")
    args = parser.parse_args(argv)

    try:
        scenarios = create_web_offline_plan(
            args.url,
            expected_title=args.expect_title,
            expected_texts=args.expect_text,
            important_selectors=args.selector,
        )
        if args.scenarios is not None:
            scenarios += _load_scenarios(args.scenarios)
        config = WebRunConfig(
            allowed_origins=args.allowed_origin or [normalize_origin(args.url)],
            allow_localhost=args.allow_localhost,
            navigation_timeout_ms=args.navigation_timeout_ms,
            action_timeout_ms=args.action_timeout_ms,
            scenario_timeout_ms=args.scenario_timeout_ms,
            screenshot_dir=args.output_dir / "screenshots",
            video_dir=args.record_video,
            slow_mo_ms=args.slow_mo_ms,
        )
        started = time.monotonic()
        results = run_web_scenarios(scenarios, config)
        duration_ms = int((time.monotonic() - started) * 1000)
    except (ValueError, ValidationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except WebExecutorUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = build_web_report(
        results,
        planning_source="offline" + ("+file" if args.scenarios else ""),
        allowed_origins=config.allowed_origins,
        scenarios_planned=len(scenarios),
        duration_ms=duration_ms,
        report_dir=args.output_dir,
    )
    out_path = write_web_report(report, args.output_dir)

    for result in results:
        print(f"{'PASS' if result.passed else 'FAIL'}  {result.scenario_id}  {result.name}")
        for step in result.steps:
            if step.error:
                print(f"      step {step.index + 1} ({step.action}): {step.error}")
        if result.screenshot_path:
            print(f"      screenshot: {result.screenshot_path}")
    api = report.summary
    print(
        f"{report.scenarios_passed}/{len(results)} scenarios passed. "
        f"API requests: {api.api_requests_total} "
        f"({api.api_http_error_responses} HTTP error responses, "
        f"{api.api_network_failures} network failures). Results: {out_path}"
    )
    if args.explain_failures:
        # Runs after the deterministic report is written; cannot change results or exit code.
        from .failure_explainer import explain_report_sync, write_explanation

        timeout = min(max(args.explain_timeout, 5.0), 120.0)
        outcome = explain_report_sync(report.model_dump(mode="json"), timeout=timeout)
        try:
            explanation_path = write_explanation(outcome, args.output_dir)
        except OSError as exc:
            print(f"warning: could not write the AI explanation: {exc}", file=sys.stderr)
        else:
            print(f"AI explanation {outcome.status}: {explanation_path}"
                  + (f" ({outcome.reason})" if outcome.reason else ""))
    return 0 if all(r.passed for r in results) else 1


def _load_scenarios(path: Path) -> list[WebScenario]:
    raw = path.read_bytes()
    if len(raw) > MAX_SCENARIO_FILE_BYTES:
        raise ValueError(f"scenario file is larger than {MAX_SCENARIO_FILE_BYTES} bytes")
    return TypeAdapter(list[WebScenario]).validate_json(raw)


if __name__ == "__main__":
    raise SystemExit(main())

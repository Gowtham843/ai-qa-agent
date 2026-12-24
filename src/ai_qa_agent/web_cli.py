"""CLI for the Day 1 web engine: offline web scenarios run in headless Chromium.

Example (sample app running on port 8000):

    python -m ai_qa_agent.web_cli --url http://127.0.0.1:8000/ --allow-localhost \\
        --expect-text "Sample Shop" --selector "[data-testid=product-list]"

Writes ``web_results.json`` and failure screenshots under ``--output-dir``.
Exit code: 0 all scenarios passed, 1 any scenario failed, 2 setup or input error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .models import WebScenario
from .web_executor import WebExecutorUnavailable, WebRunConfig, run_web_scenarios
from .web_offline_planner import create_web_offline_plan
from .web_policy import normalize_origin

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
        )
        results = run_web_scenarios(scenarios, config)
    except (ValueError, ValidationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except WebExecutorUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "planning_source": "offline" + ("+file" if args.scenarios else ""),
        "allowed_origins": config.allowed_origins,
        "scenarios_planned": len(scenarios),
        "scenarios_executed": len(results),
        "scenarios_passed": sum(r.passed for r in results),
        "results": [r.model_dump(mode="json") for r in results],
    }
    out_path = args.output_dir / "web_results.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    for result in results:
        print(f"{'PASS' if result.passed else 'FAIL'}  {result.name}")
        for step in result.steps:
            if step.error:
                print(f"      step {step.index + 1} ({step.action}): {step.error}")
        if result.screenshot_path:
            print(f"      screenshot: {result.screenshot_path}")
    print(f"{payload['scenarios_passed']}/{len(results)} scenarios passed. Results: {out_path}")
    return 0 if all(r.passed for r in results) else 1


def _load_scenarios(path: Path) -> list[WebScenario]:
    raw = path.read_bytes()
    if len(raw) > MAX_SCENARIO_FILE_BYTES:
        raise ValueError(f"scenario file is larger than {MAX_SCENARIO_FILE_BYTES} bytes")
    return TypeAdapter(list[WebScenario]).validate_json(raw)


if __name__ == "__main__":
    raise SystemExit(main())

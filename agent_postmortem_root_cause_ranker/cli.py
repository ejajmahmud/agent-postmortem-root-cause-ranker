"""CLI entrypoint for agent-postmortem-root-cause-ranker."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import PostmortemConfig, PostmortemInputError, RunTelemetry, rank_postmortem_causes


def _demo_telemetry() -> RunTelemetry:
    return RunTelemetry(
        run_id="run-demo-50",
        final_status="failed",
        context_tokens_used=119_500,
        context_window_limit=128_000,
        schema_validation_errors=3,
        loop_repeats=2,
        budget_tripped=False,
        steps=[
            {"tool": "grep_code", "status": "ok"},
            {"tool": "read_file", "status": "ok"},
            {"tool": "patch_file", "status": "error", "error": "SchemaValidationError: missing line_end"},
            {"tool": "patch_file", "status": "error", "error": "SchemaValidationError: invalid JSON"},
            {"tool": "patch_file", "status": "error", "error": "SchemaValidationError: truncated args"},
        ],
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-postmortem-root-cause-ranker",
        description="Correlate failed agent run telemetry to rank root-cause hypotheses and remediations.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in failed agent postmortem demo")
    parser.add_argument("--input", type=str, help="Path to JSON telemetry file")
    args = parser.parse_args(argv)

    cfg = PostmortemConfig()

    if args.demo:
        rep = rank_postmortem_causes(_demo_telemetry(), config=cfg)
        print(json.dumps({"demo": True, "report": rep.to_dict()}, indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <path.json> or --demo")

    try:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        telemetry = RunTelemetry.from_dict(raw)
        rep = rank_postmortem_causes(telemetry, config=cfg)
    except (OSError, json.JSONDecodeError, PostmortemInputError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(rep.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

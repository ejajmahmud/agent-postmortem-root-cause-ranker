"""Unit tests for agent-postmortem-root-cause-ranker."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from agent_postmortem_root_cause_ranker import (
    PostmortemInputError,
    RunTelemetry,
    rank_postmortem_causes,
)
from agent_postmortem_root_cause_ranker.cli import main as cli_main


class TestAgentPostmortemRootCauseRanker(unittest.TestCase):
    def test_context_saturation_plus_schema_drift_ranks_first(self) -> None:
        t = RunTelemetry(
            run_id="r1",
            context_tokens_used=122_000,
            context_window_limit=128_000,
            schema_validation_errors=2,
            steps=[{"tool": "emit", "status": "ok"}],
        )
        rep = rank_postmortem_causes(t)
        self.assertEqual(rep.primary_cause, "CONTEXT_WINDOW_SATURATION")
        self.assertGreater(rep.signals.context_utilization, 0.90)
        self.assertTrue(rep.recommended_actions)

    def test_tool_error_burst_streak_ranks_primary(self) -> None:
        t = RunTelemetry(
            run_id="r2",
            context_tokens_used=10_000,
            context_window_limit=128_000,
            steps=[
                {"tool": "sql", "status": "error", "error": "timeout"},
                {"tool": "sql", "status": "error", "error": "timeout"},
                {"tool": "sql", "status": "error", "error": "timeout"},
                {"tool": "sql", "status": "error", "error": "timeout"},
            ],
        )
        rep = rank_postmortem_causes(t)
        self.assertEqual(rep.primary_cause, "TOOL_ERROR_BURST_SPIRAL")
        self.assertEqual(rep.signals.max_consecutive_tool_errors, 4)

    def test_budget_trip_and_rate_limit_signals(self) -> None:
        t = RunTelemetry(
            run_id="r3",
            budget_tripped=True,
            budget_trip_metric="max_usd",
            steps=[{"tool": "llm", "status": "error", "error": "HTTP 429 rate limit exceeded"}],
        )
        rep = rank_postmortem_causes(t)
        codes = {h.cause_code for h in rep.hypotheses}
        self.assertIn("BUDGET_OR_TIMEOUT_TRIP", codes)
        self.assertIn("UPSTREAM_RATE_LIMIT_OR_AUTH", codes)

    def test_loop_stagnation_hypothesis(self) -> None:
        t = RunTelemetry(run_id="r4", loop_repeats=3, context_tokens_used=5000, context_window_limit=100_000)
        rep = rank_postmortem_causes(t)
        self.assertEqual(rep.primary_cause, "AGENT_LOOP_STAGNATION")

    def test_unclassified_fallback_when_no_anomalies(self) -> None:
        t = RunTelemetry(run_id="r5", final_status="failed", error_message="segfault in child")
        rep = rank_postmortem_causes(t)
        self.assertEqual(rep.primary_cause, "UNCLASSIFIED_RUNTIME_ERROR")

    def test_invalid_telemetry_raises(self) -> None:
        with self.assertRaises(PostmortemInputError):
            RunTelemetry(run_id="", context_window_limit=1000)
        with self.assertRaises(PostmortemInputError):
            RunTelemetry(run_id="r6", context_window_limit=0)

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["demo"])
        self.assertEqual(data["report"]["run_id"], "run-demo-50")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "telemetry.json"
            p.write_text(
                json.dumps(
                    {
                        "run_id": "cli-run",
                        "context_tokens_used": 120000,
                        "context_window_limit": 128000,
                        "schema_validation_errors": 2,
                    }
                ),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(buf2.getvalue())["primary_cause"], "CONTEXT_WINDOW_SATURATION")


if __name__ == "__main__":
    unittest.main()

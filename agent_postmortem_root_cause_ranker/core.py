"""Core telemetry signal extraction and multi-factor root-cause correlation ranker."""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


class PostmortemInputError(ValueError):
    """Raised when failed run telemetry is malformed or missing required bounds."""


@dataclass(frozen=True)
class RunTelemetry:
    """Consolidated telemetry from a failed or degraded autonomous agent run."""

    run_id: str
    final_status: str = "failed"
    context_tokens_used: int = 0
    context_window_limit: int = 128_000
    schema_validation_errors: int = 0
    budget_tripped: bool = False
    budget_trip_metric: str = ""
    loop_repeats: int = 0
    timeout_count: int = 0
    error_message: str = ""
    steps: Sequence[Dict[str, Any]] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.run_id:
            raise PostmortemInputError("RunTelemetry.run_id cannot be empty.")
        if self.context_window_limit <= 0:
            raise PostmortemInputError("context_window_limit must be > 0.")
        if self.context_tokens_used < 0 or self.schema_validation_errors < 0 or self.loop_repeats < 0:
            raise PostmortemInputError("Telemetry counters cannot be negative.")

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RunTelemetry":
        if not isinstance(data, dict):
            raise PostmortemInputError("Telemetry payload must be a JSON object.")
        return cls(
            run_id=str(data.get("run_id", "")),
            final_status=str(data.get("final_status", "failed")),
            context_tokens_used=int(data.get("context_tokens_used", 0)),
            context_window_limit=int(data.get("context_window_limit", 128_000)),
            schema_validation_errors=int(data.get("schema_validation_errors", 0)),
            budget_tripped=bool(data.get("budget_tripped", False)),
            budget_trip_metric=str(data.get("budget_trip_metric", "")),
            loop_repeats=int(data.get("loop_repeats", 0)),
            timeout_count=int(data.get("timeout_count", 0)),
            error_message=str(data.get("error_message", "")),
            steps=list(data.get("steps", [])),
        )


@dataclass(frozen=True)
class PostmortemConfig:
    """Thresholds for signal correlation and hypothesis emission."""

    context_critical_ratio: float = 0.90
    context_elevated_ratio: float = 0.78
    tool_error_burst_streak: int = 3
    min_confidence_to_report: float = 0.15


@dataclass(frozen=True)
class TelemetrySignals:
    """Normalized quantitative signals extracted from RunTelemetry."""

    context_utilization: float
    total_steps: int
    tool_error_count: int
    tool_error_rate: float
    max_consecutive_tool_errors: int
    rate_limit_or_auth_errors: int
    schema_validation_errors: int
    loop_repeats: int
    timeout_count: int
    budget_tripped: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "context_utilization": round(self.context_utilization, 4),
            "total_steps": self.total_steps,
            "tool_error_count": self.tool_error_count,
            "tool_error_rate": round(self.tool_error_rate, 4),
            "max_consecutive_tool_errors": self.max_consecutive_tool_errors,
            "rate_limit_or_auth_errors": self.rate_limit_or_auth_errors,
            "schema_validation_errors": self.schema_validation_errors,
            "loop_repeats": self.loop_repeats,
            "timeout_count": self.timeout_count,
            "budget_tripped": self.budget_tripped,
        }


@dataclass(frozen=True)
class RootCauseHypothesis:
    """Ranked root-cause hypothesis with supporting evidence and remediation."""

    cause_code: str
    title: str
    confidence: float
    score: float
    evidence: Tuple[str, ...]
    remediation: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cause_code": self.cause_code,
            "title": self.title,
            "confidence": round(self.confidence, 4),
            "score": round(self.score, 2),
            "evidence": list(self.evidence),
            "remediation": self.remediation,
        }


@dataclass(frozen=True)
class PostmortemReport:
    """Ranked root-cause postmortem diagnosis and prioritized action list."""

    run_id: str
    primary_cause: str
    signals: TelemetrySignals
    hypotheses: Tuple[RootCauseHypothesis, ...]
    recommended_actions: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "primary_cause": self.primary_cause,
            "signals": self.signals.to_dict(),
            "hypotheses": [h.to_dict() for h in self.hypotheses],
            "recommended_actions": list(self.recommended_actions),
        }


def _extract_signals(t: RunTelemetry) -> TelemetrySignals:
    ctx_util = t.context_tokens_used / float(t.context_window_limit)
    total_steps = len(t.steps)
    err_count = 0
    cur_streak = 0
    max_streak = 0
    upstream_errors = 0

    for st in t.steps:
        status = str(st.get("status", "ok")).lower()
        err_txt = str(st.get("error", ""))
        is_err = status in {"error", "failed", "timeout"} or bool(err_txt)
        if is_err:
            err_count += 1
            cur_streak += 1
            max_streak = max(max_streak, cur_streak)
            low = err_txt.lower()
            if any(tok in low for tok in ("429", "rate limit", "quota", "401", "403", "unauthorized")):
                upstream_errors += 1
        else:
            cur_streak = 0

    low_msg = t.error_message.lower()
    if any(tok in low_msg for tok in ("429", "rate limit", "quota", "401", "403")):
        upstream_errors += 1

    err_rate = (err_count / total_steps) if total_steps > 0 else (1.0 if t.error_message else 0.0)
    return TelemetrySignals(
        context_utilization=ctx_util,
        total_steps=total_steps,
        tool_error_count=err_count,
        tool_error_rate=err_rate,
        max_consecutive_tool_errors=max_streak,
        rate_limit_or_auth_errors=upstream_errors,
        schema_validation_errors=t.schema_validation_errors,
        loop_repeats=t.loop_repeats,
        timeout_count=t.timeout_count,
        budget_tripped=t.budget_tripped,
    )


def rank_postmortem_causes(
    telemetry: RunTelemetry,
    config: Optional[PostmortemConfig] = None,
) -> PostmortemReport:
    """Correlate run telemetry signals to rank root-cause hypotheses and remediations."""
    cfg = config or PostmortemConfig()
    sig = _extract_signals(telemetry)

    candidates: List[Tuple[str, str, float, List[str], str]] = []

    # 1. Context window saturation / truncation drift
    ctx_score = 0.0
    ctx_ev: List[str] = []
    if sig.context_utilization >= cfg.context_critical_ratio:
        ctx_score += 55.0 + min(25.0, (sig.context_utilization - cfg.context_critical_ratio) * 250.0)
        ctx_ev.append(f"Context utilization reached {sig.context_utilization:.1%} (>= {cfg.context_critical_ratio:.0%}).")
    elif sig.context_utilization >= cfg.context_elevated_ratio:
        ctx_score += 25.0
        ctx_ev.append(f"Context utilization elevated at {sig.context_utilization:.1%}.")
    if sig.context_utilization >= cfg.context_elevated_ratio and sig.schema_validation_errors > 0:
        ctx_score += 18.0
        ctx_ev.append(f"Co-occurred with {sig.schema_validation_errors} schema validation failure(s) (truncation/drift).")
    if ctx_score > 0:
        candidates.append((
            "CONTEXT_WINDOW_SATURATION",
            "Context Window Saturation & Output Drift",
            ctx_score,
            ctx_ev,
            "Enable trajectory compaction/summarization at 75% context and trim verbose tool outputs.",
        ))

    # 2. Tool error burst / retry spiral
    err_score = 0.0
    err_ev: List[str] = []
    if sig.max_consecutive_tool_errors >= cfg.tool_error_burst_streak:
        err_score += 45.0 + min(30.0, (sig.max_consecutive_tool_errors - cfg.tool_error_burst_streak) * 10.0)
        err_ev.append(f"Consecutive tool error streak of {sig.max_consecutive_tool_errors} calls.")
    elif sig.tool_error_rate >= 0.5 and sig.tool_error_count >= 2:
        err_score += 35.0
        err_ev.append(f"High tool error rate {sig.tool_error_rate:.0%} ({sig.tool_error_count}/{sig.total_steps}).")
    if sig.loop_repeats > 0 and sig.tool_error_count > 0:
        err_score += 15.0
        err_ev.append(f"Error burst amplified by {sig.loop_repeats} repeated loop cycle(s).")
    if err_score > 0:
        candidates.append((
            "TOOL_ERROR_BURST_SPIRAL",
            "Tool Execution Error Burst / Retry Spiral",
            err_score,
            err_ev,
            "Add tool-level circuit breakers, improve tool error messages, and fail fast after 2 identical errors.",
        ))

    # 3. Schema / structured output contract mismatch
    sch_score = 0.0
    sch_ev: List[str] = []
    if sig.schema_validation_errors > 0:
        sch_score += min(70.0, 22.0 * sig.schema_validation_errors)
        sch_ev.append(f"Observed {sig.schema_validation_errors} structured-output schema validation error(s).")
        if sig.context_utilization < cfg.context_elevated_ratio:
            sch_score += 12.0
            sch_ev.append("Schema failures occurred under healthy context budget, pointing to prompt/schema mismatch.")
        candidates.append((
            "SCHEMA_CONTRACT_FAILURE",
            "Structured Output / Tool Schema Mismatch",
            sch_score,
            sch_ev,
            "Enforce strict JSON schema decoding / constrained output and simplify nested tool parameter schemas.",
        ))

    # 4. Agent loop / cycle stagnation
    loop_score = 0.0
    loop_ev: List[str] = []
    if sig.loop_repeats > 0:
        loop_score += min(75.0, 30.0 + 15.0 * sig.loop_repeats)
        loop_ev.append(f"Trajectory exhibited {sig.loop_repeats} repeated cycle(s) without convergence.")
        candidates.append((
            "AGENT_LOOP_STAGNATION",
            "Infinite Loop / Oscillation Stagnation",
            loop_score,
            loop_ev,
            "Attach TrajectoryCycleDetector to inject pivot prompts or halt after 2 period-k repetitions.",
        ))

    # 5. Budget / cost / timeout circuit trip
    bud_score = 0.0
    bud_ev: List[str] = []
    if sig.budget_tripped:
        bud_score += 65.0
        bud_ev.append(f"Hierarchical budget circuit breaker tripped ({telemetry.budget_trip_metric or 'cap'}).")
    if sig.timeout_count > 0:
        bud_score += min(45.0, 25.0 * sig.timeout_count)
        bud_ev.append(f"Recorded {sig.timeout_count} execution timeout(s).")
    if bud_score > 0:
        candidates.append((
            "BUDGET_OR_TIMEOUT_TRIP",
            "Budget Circuit Trip or Wall-Clock Timeout",
            bud_score,
            bud_ev,
            "Raise task budget headroom or delegate subtasks to lighter models with bounded subagent depth.",
        ))

    # 6. Upstream rate-limit or auth failure
    if sig.rate_limit_or_auth_errors > 0:
        up_score = min(85.0, 48.0 + 15.0 * sig.rate_limit_or_auth_errors)
        candidates.append((
            "UPSTREAM_RATE_LIMIT_OR_AUTH",
            "Upstream API Rate Limit (429) or Auth Error",
            up_score,
            [f"Detected {sig.rate_limit_or_auth_errors} rate-limit/auth failure signal(s)."],
            "Implement exponential backoff with jitter, check API quota/credentials, and configure fallback providers.",
        ))

    if not candidates:
        candidates.append((
            "UNCLASSIFIED_RUNTIME_ERROR",
            "Unclassified Runtime Exception",
            30.0,
            [telemetry.error_message or f"Run ended with status '{telemetry.final_status}' without strong anomaly counters."],
            "Inspect raw stderr stack trace and enable structured OTel gen_ai.* span capture.",
        ))

    total_raw = sum(c[2] for c in candidates) or 1.0
    hypotheses: List[RootCauseHypothesis] = []
    for code, title, raw_sc, ev, rem in sorted(candidates, key=lambda x: (-x[2], x[0])):
        conf = raw_sc / total_raw
        if conf >= cfg.min_confidence_to_report or not hypotheses:
            hypotheses.append(
                RootCauseHypothesis(
                    cause_code=code,
                    title=title,
                    confidence=conf,
                    score=raw_sc,
                    evidence=tuple(ev),
                    remediation=rem,
                )
            )

    actions = tuple(dict.fromkeys(h.remediation for h in hypotheses[:3]))
    return PostmortemReport(
        run_id=telemetry.run_id,
        primary_cause=hypotheses[0].cause_code,
        signals=sig,
        hypotheses=tuple(hypotheses),
        recommended_actions=actions,
    )

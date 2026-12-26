"""Correlates failed agent run telemetry into ranked root-cause hypotheses and remediations."""
from .core import (
    PostmortemConfig,
    PostmortemInputError,
    PostmortemReport,
    RootCauseHypothesis,
    RunTelemetry,
    TelemetrySignals,
    rank_postmortem_causes,
)

__version__ = "0.1.0"
__all__ = [
    "PostmortemConfig",
    "PostmortemInputError",
    "PostmortemReport",
    "RootCauseHypothesis",
    "RunTelemetry",
    "TelemetrySignals",
    "rank_postmortem_causes",
]

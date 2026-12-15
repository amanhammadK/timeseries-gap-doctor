"""timeseries-gap-doctor: time-series integrity auditor and deterministic gap-repair toolkit."""

from .audit import audit_records, audit_series, repair_series
from .io import load_records, parse_duration_seconds, parse_timestamp, write_records
from .models import (
    AuditConfig,
    AuditReport,
    CadenceInfo,
    DstTransition,
    DuplicateGroup,
    GapInterval,
    HampelOutlier,
    NonMonotonicEvent,
    ParseIssue,
    Record,
    RepairConfig,
    RepairResult,
    RepairSummary,
    StepChange,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AuditConfig",
    "AuditReport",
    "CadenceInfo",
    "DstTransition",
    "DuplicateGroup",
    "GapInterval",
    "HampelOutlier",
    "NonMonotonicEvent",
    "ParseIssue",
    "Record",
    "RepairConfig",
    "RepairResult",
    "RepairSummary",
    "StepChange",
    "audit_records",
    "audit_series",
    "load_records",
    "parse_duration_seconds",
    "parse_timestamp",
    "repair_series",
    "write_records",
]

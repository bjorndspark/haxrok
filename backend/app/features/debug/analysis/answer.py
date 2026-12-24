"""A coding agent's answer to a prepared review, checked from the run's record.

``service.prepare_review`` records the review's input in one process, and
``check`` reads the record in another. What follows is what the web page's
review does with the model's structured answer: ``diagram.checked``, the
findings' keys and the diff against the baseline, each recorded in the same
shape, so ``replay`` reads the run. No model call, no Redis.
"""

from collections.abc import Sequence
from typing import Any

from app.core.clock import get_clock
from app.features.debug.analysis import diagram, keys, record, review_file
from app.features.debug.schemas import Analysis, CheckedAnalysis, Claim


def check(
    lines: Sequence[dict[str, Any]], analysis: Analysis[Claim], recorder: record.Recorder
) -> CheckedAnalysis:
    """Check ``analysis`` against the context in ``lines``, the run's record,
    and append the answer, the keys, the diff and the result to ``recorder``.
    Each call adds its own lines; a reader takes the last. Raises
    ``ValueError`` for a record ``prepare_review`` didn't write."""
    given = record.last(lines, "input")
    baseline = record.baseline_from(record.last(lines, "baseline"))
    ctx = record.evidence_context(record.last(lines, "context"))
    recorder.append(
        "model",
        {
            "name": "debug_analysis",
            "prompt": "REVIEW_STRUCTURE",
            "language": given["language"],
            "answer": analysis,
            "by": "coding agent",
        },
    )
    checked = diagram.checked(analysis, ctx.evidence, ctx.findings, ctx.calculations)
    found = keys.build(ctx.evidence.design, checked, ctx.findings, ctx.warnings, ctx.calculations)
    recorder.append("keys", {"findings": found})
    diff = review_file.compare(
        baseline,
        given["project"],
        recorder.run_id,
        get_clock().now(),
        found,
        checked,
        ctx.findings,
        ctx.warnings,
        ctx.calculations,
    )
    recorder.append("event", {"event": "review_diff", "data": diff})
    recorder.append("event", {"event": "result", "data": checked})
    return checked

"""AI release gate.

For each capability that is gated or enabled, measure its golden set and
compare the score with the gate threshold. Prints one row per capability and
exits 1 when an enabled capability fails or has no golden set.

With --offline no model is called and no network is used. Scoring needs live
calls, so offline mode checks structure and the last recorded score: each
enabled capability must have an active golden set with at least 5 active
cases, a threshold, an owner, and a last measured score at or above the
threshold. Run from apps/api with the project virtualenv.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.db.models.ai import Capability
from app.db.session import owner_session
from app.services import evaluation


def _selected(session) -> list[Capability]:
    rows = list(
        session.execute(select(Capability).order_by(Capability.code)).scalars()
    )
    return [
        row
        for row in rows
        if row.gate_enforced or row.state == "enabled"
    ]


def _offline_row(session, capability: Capability) -> tuple[str, str, str, bool]:
    threshold = capability.gate_threshold
    problems: list[str] = []
    golden = evaluation.active_set(session, capability.code)
    if golden is None:
        problems.append("no golden set")
        cases = 0
    else:
        cases = len([case for case in golden.cases if case.active])
        if cases < 5:
            problems.append(f"{cases} cases")
    if threshold is None:
        problems.append("no threshold")
    if capability.owner_id is None:
        problems.append("no owner")
    score = capability.last_score
    if score is None:
        problems.append("never measured")
    elif threshold is not None and score < threshold:
        problems.append("last score below threshold")
    score_text = f"{score:.4f}" if score is not None else "not measured"
    threshold_text = f"{threshold:.4f}" if threshold is not None else "none"
    if problems:
        return score_text, threshold_text, f"FAIL ({', '.join(problems)})", False
    return score_text, threshold_text, "PASS", True


def _online_row(session, capability: Capability, entity: str) -> tuple[str, str, str, bool]:
    threshold = capability.gate_threshold
    threshold_text = f"{threshold:.4f}" if threshold is not None else "none"
    if threshold is None:
        return "not measured", threshold_text, "FAIL (no threshold)", False
    try:
        measurement = evaluation.measure(session, capability, entity)
    except evaluation.NotMeasurable as exc:
        return "not measured", threshold_text, f"FAIL ({exc})", False
    passed = measurement.score >= threshold
    return (
        f"{measurement.score:.4f}",
        threshold_text,
        "PASS" if passed else "FAIL",
        passed,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="AI release gate")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Make no model calls. Check golden set structure and the last recorded score.",
    )
    parser.add_argument("--entity", default="EAI")
    args = parser.parse_args()

    failed_enabled = False
    with owner_session() as session:
        print("code | score | threshold | result")
        for capability in _selected(session):
            if args.offline:
                score, threshold, verdict, passed = _offline_row(session, capability)
            else:
                score, threshold, verdict, passed = _online_row(
                    session, capability, args.entity
                )
            print(f"{capability.code} | {score} | {threshold} | {verdict}")
            if capability.state == "enabled" and not passed:
                failed_enabled = True
        session.rollback()

    if args.offline:
        print(
            "Offline mode: no model was called. Each enabled capability was "
            "checked for an active golden set with at least 5 cases, a "
            "threshold, an owner and a last score at or above the threshold."
        )
    return 1 if failed_enabled else 0


if __name__ == "__main__":
    raise SystemExit(main())

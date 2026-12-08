"""The statuses a requester sees, and who acts next.

Legal works a request through many internal states. The requester is shown
eight, in their own words, and is told whose turn it is without being told
what Legal or an approver is discussing. Worked out on every read from the
request and its matter, so it is never stale.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.enums import MatterState as S

RECEIVED = "Received"
UNDER_REVIEW = "Under review"
INFORMATION_REQUIRED = "More information required"
IN_PROGRESS = "In progress"
AWAITING_APPROVAL = "Awaiting internal approval"
AWAITING_SIGNATURE = "Awaiting signature"
COMPLETED = "Completed"
CLOSED = "Closed"

STATUSES: tuple[str, ...] = (
    RECEIVED,
    UNDER_REVIEW,
    INFORMATION_REQUIRED,
    IN_PROGRESS,
    AWAITING_APPROVAL,
    AWAITING_SIGNATURE,
    COMPLETED,
    CLOSED,
)

YOU = "You"
LEGAL = "Legal"
APPROVER = "An internal approver"
SIGNATORY = "A signatory"

#: The path a request normally takes, in order. "More information required"
#: and "Closed" are detours, shown only when the request is in them.
PATH: tuple[str, ...] = (
    RECEIVED,
    UNDER_REVIEW,
    IN_PROGRESS,
    AWAITING_APPROVAL,
    AWAITING_SIGNATURE,
    COMPLETED,
)

STATE_STATUS: dict[str, str] = {
    S.SUBMITTED.value: RECEIVED,
    S.IN_TRIAGE.value: UNDER_REVIEW,
    S.RETURNED_FOR_INFORMATION.value: UNDER_REVIEW,
    S.ACCEPTED.value: IN_PROGRESS,
    S.DRAFTING.value: IN_PROGRESS,
    S.IN_REVIEW.value: IN_PROGRESS,
    S.ESCALATED.value: IN_PROGRESS,
    S.ON_HOLD.value: IN_PROGRESS,
    S.IN_APPROVAL.value: AWAITING_APPROVAL,
    S.AWAITING_SIGNATURE.value: AWAITING_SIGNATURE,
    S.EXECUTED.value: COMPLETED,
    S.ACTIVE.value: COMPLETED,
    S.AMENDED.value: COMPLETED,
    S.EXPIRED.value: CLOSED,
    S.TERMINATED.value: CLOSED,
    S.ARCHIVED.value: CLOSED,
    S.CLOSED_WITHOUT_MATTER.value: CLOSED,
}

NEXT_BY_STATUS: dict[str, str | None] = {
    RECEIVED: LEGAL,
    UNDER_REVIEW: LEGAL,
    INFORMATION_REQUIRED: YOU,
    IN_PROGRESS: LEGAL,
    AWAITING_APPROVAL: APPROVER,
    AWAITING_SIGNATURE: SIGNATORY,
    COMPLETED: None,
    CLOSED: None,
}


@dataclass(frozen=True)
class RequesterView:
    status: str
    next_action_by: str | None


def resolve(
    request_status: str,
    matter_status: str | None,
    *,
    waiting_on_requester: bool = False,
) -> RequesterView:
    """Map the request and its matter to what the requester is shown.

    "More information required" holds only while Legal's return is open on the
    request itself, which is the only state the requester can answer from. A
    draft waiting on the requester's own confirmation makes them the next to
    act while the matter is in approval.
    """
    if request_status == S.RETURNED_FOR_INFORMATION.value:
        return RequesterView(INFORMATION_REQUIRED, YOU)
    current = matter_status or request_status
    status = STATE_STATUS.get(current, IN_PROGRESS)
    if status == AWAITING_APPROVAL and waiting_on_requester:
        return RequesterView(status, YOU)
    return RequesterView(status, NEXT_BY_STATUS[status])

"""The statuses a requester sees, and who acts next.

Legal works a request through many internal states. The requester is shown
nine, in their own words, and is told whose turn it is without being told
what Legal or an approver is discussing. Worked out on every read from the
request and its matter, so it is never stale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.domain.enums import MatterState as S

RECEIVED = "Received"
UNDER_REVIEW = "Under review"
INFORMATION_REQUIRED = "More information required"
IN_PROGRESS = "In progress"
ON_HOLD = "On hold"
AWAITING_APPROVAL = "Awaiting internal approval"
AWAITING_SIGNATURE = "Awaiting signature"
COMPLETED = "Completed"
CLOSED = "Closed"

STATUSES: tuple[str, ...] = (
    RECEIVED,
    UNDER_REVIEW,
    INFORMATION_REQUIRED,
    IN_PROGRESS,
    ON_HOLD,
    AWAITING_APPROVAL,
    AWAITING_SIGNATURE,
    COMPLETED,
    CLOSED,
)

YOU = "You"
LEGAL = "Legal"
APPROVER = "An internal approver"
SIGNATORY = "A signatory"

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
    S.ON_HOLD.value: ON_HOLD,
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
    ON_HOLD: LEGAL,
    AWAITING_APPROVAL: APPROVER,
    AWAITING_SIGNATURE: SIGNATORY,
    COMPLETED: None,
    CLOSED: None,
}


def lagos_today() -> date:
    return datetime.now(ZoneInfo("Africa/Lagos")).date()


@dataclass(frozen=True)
class RequesterView:
    status: str
    next_action_by: str | None
    requested_date: date | None = None
    agreed_date: date | None = None
    date_state: str = "not_confirmed"
    overdue_since: date | None = None
    revised: bool = False
    revised_at: datetime | None = None


def date_state_for(
    status: str, agreed_date: date | None, *, today: date | None = None
) -> tuple[str, date | None]:
    if agreed_date is None:
        return "not_confirmed", None
    if status not in (COMPLETED, CLOSED) and agreed_date < (today or lagos_today()):
        return "overdue", agreed_date
    return "on_track", None


def resolve(
    request_status: str,
    matter_status: str | None,
    *,
    waiting_on_requester: bool = False,
    requested_date: date | None = None,
    agreed_date: date | None = None,
    today: date | None = None,
    change_count: int = 0,
    revised_at: datetime | None = None,
) -> RequesterView:
    """Map the request and its matter to what the requester is shown.

    "More information required" holds only while Legal's return is open on the
    request itself, which is the only state the requester can answer from. A
    draft waiting on the requester's own confirmation makes them the next to
    act while the matter is in approval.
    """
    if request_status == S.RETURNED_FOR_INFORMATION.value:
        status = INFORMATION_REQUIRED
        state, overdue = date_state_for(status, agreed_date, today=today)
        return RequesterView(
            status, YOU, requested_date, agreed_date, state, overdue,
            change_count > 1, revised_at,
        )
    current = matter_status or request_status
    status = STATE_STATUS.get(current, IN_PROGRESS)
    state, overdue = date_state_for(status, agreed_date, today=today)
    next_by = (
        YOU if (status == AWAITING_APPROVAL and waiting_on_requester)
        else NEXT_BY_STATUS[status]
    )
    return RequesterView(
        status, next_by, requested_date, agreed_date, state, overdue,
        change_count > 1, revised_at,
    )

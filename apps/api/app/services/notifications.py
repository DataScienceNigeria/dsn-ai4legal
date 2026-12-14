"""Notification and connector dispatch through the outbox.

Connector failure degrades gracefully, queues work, alerts the owner and never
silently drops a legal event (PRD section 11.2). Every outbound call is
recorded against a registered connector, and an unregistered connector is
refused rather than delivered.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models.platform import Connector, EgressLog, Notification, OutboxEvent
from app.domain.enums import CLASS_RANK, DataClass

ACTION_KINDS = frozenset(
    {
        "urgent_request",
        "privacy_flag",
        "request_resubmitted",
        "dpia_submitted",
        "contract_issue",
        "change_request",
        "approval_waiting",
        "findings_raised",
        "consultant_review",
    }
)

ROUTES = {
    "matter": "/workspace/matters/{id}",
    "matter_review": "/workspace/review?matter={id}",
    "request": "/workspace/triage/{id}",
    "portal_request": "/portal/status",
    "portal_draft": "/portal/status/{id}",
    "assessment": "/workspace/assessments/{id}",
    "portal_assessment": "/portal/assessments/{id}",
    "contract": "/workspace/agreements/{id}/{tab}",
    "portal_contract": "/portal/contracts",
    "approval": "/portal/confirmations/{id}",
    "consultant_review": "/consultant",
    "clause_version": "/workspace/library?tab=clauses&clause={key}",
    "template_version": "/workspace/library/{key}",
}

DEFAULT_SECTIONS = {"portal_request": "request-{id}"}


@dataclass(frozen=True)
class Target:
    """The record a notification opens, and where on its page.

    The link is always built from these parts, so the stored target and the
    stored link cannot drift apart. ``key`` is for routes that address a record
    by its code rather than its id, such as a template in the library.
    """

    type: str
    id: uuid.UUID
    tab: str | None = None
    section: str | None = None
    key: str | None = None

    @property
    def href(self) -> str:
        path = ROUTES[self.type].format(id=self.id, tab=self.tab or "", key=quote(self.key or ""))
        if self.tab and "{tab}" not in ROUTES[self.type]:
            path += ("&" if "?" in path else "?") + f"tab={self.tab}"
        section = self.section or DEFAULT_SECTIONS.get(self.type, "").format(id=self.id)
        if section:
            path += f"#{section}"
        return path


def current_target(session: Session, row: Notification) -> Target | None:
    """The stored target, followed to where the record lives now.

    A request that has since been accepted lives on as a matter, so a legal
    notification about the request opens the matter rather than a triage page
    for work that is finished.
    """
    if row.target_type is None or row.target_id is None:
        return None
    if row.target_type == "request":
        from app.db.models.matter import Matter

        matter_id = session.execute(
            select(Matter.id)
            .where(Matter.request_id == row.target_id)
            .order_by(Matter.created_at, Matter.id)
            .limit(1)
        ).scalar()
        if matter_id is not None:
            return Target("matter", matter_id)
    return Target(row.target_type, row.target_id, row.tab, row.section)


def absolute_link(target: Target | None) -> str | None:
    if target is None:
        return None
    from app.core.config import settings

    return f"{settings.dsnlai_web_base_url.rstrip('/')}{target.href}"


def resolve(
    session: Session,
    *,
    kinds: list[str],
    target_id: uuid.UUID | None = None,
    section: str | None = None,
) -> int:
    """Settle the outstanding notifications for work that is now done.

    Called from the action itself: the approval decided, the request triaged,
    the issue closed. Every recipient's copy is settled at once, including
    copies addressed to people other than the one who acted, which is why it
    goes through a database function rather than the recipient-only policy.
    """
    if target_id is None and section is None:
        return 0
    return session.execute(
        text("SELECT dsnlai_resolve_notifications(:target, :kinds, :section)"),
        {"target": target_id, "kinds": list(kinds), "section": section},
    ).scalar_one()


class ConnectorRefused(PermissionError):
    """The connector is unregistered, inactive, or not cleared for the class."""


def enqueue(
    session: Session,
    topic: str,
    payload: dict[str, Any],
    available_at: datetime | None = None,
) -> OutboxEvent:
    event = OutboxEvent(
        topic=topic,
        payload=payload,
        available_at=available_at or datetime.now(UTC),
    )
    session.add(event)
    return event


def assert_connector_permitted(
    session: Session, connector_code: str, data_class: DataClass
) -> Connector:
    connector = session.execute(
        select(Connector).where(Connector.code == connector_code)
    ).scalar_one_or_none()

    if connector is None:
        raise ConnectorRefused(
            f"{connector_code} is not a registered connector. An unregistered route out "
            "of the platform is a security incident, not a convenience."
        )
    if not connector.active:
        raise ConnectorRefused(f"The {connector.name} connector is switched off.")

    permitted = connector.permitted_data_classes or []
    highest = max((CLASS_RANK[DataClass(c)] for c in permitted), default=-1)
    if CLASS_RANK[data_class] > highest:
        raise ConnectorRefused(
            f"The {connector.name} connector is not cleared to carry {data_class.value} "
            "content."
        )
    return connector


def log_egress(
    session: Session,
    connector_code: str,
    purpose: str,
    data_class: DataClass,
    record_reference: str | None = None,
    result: str = "success",
    detail: str | None = None,
) -> None:
    session.add(
        EgressLog(
            occurred_at=datetime.now(UTC),
            connector_code=connector_code,
            purpose=purpose,
            record_reference=record_reference,
            data_class=data_class.value,
            result=result,
            detail=detail,
        )
    )


def notify(
    session: Session,
    *,
    connector_code: str,
    recipients: list[str],
    subject: str,
    body: str,
    data_class: DataClass = DataClass.INTERNAL,
    record_reference: str | None = None,
    matter_id: uuid.UUID | None = None,
    target: Target | None = None,
) -> OutboxEvent:
    """Queue an administrative message.

    Substantive external communication is never sent by the platform on its own.
    Everything routed here is administrative and templated. A message about a
    record carries the same exact link the bell opens, made absolute.
    """
    link = absolute_link(target)
    if link:
        body = f"{body}\n\nOpen it here: {link}"
    connector = assert_connector_permitted(session, connector_code, data_class)
    from app.core.config import settings
    from app.services.connectors import ensure_active

    if settings.dsnlai_notify_transport == "smtp":
        ensure_active(session, "smtp_mail")
    elif settings.dsnlai_notify_transport == "webhook":
        ensure_active(session, "outbound_webhook")
    log_egress(
        session, connector.code, subject, data_class, record_reference, "queued"
    )
    return enqueue(
        session,
        topic="notification",
        payload={
            "connector": connector.code,
            "recipients": recipients,
            "subject": subject,
            "body": body,
            "matter_id": str(matter_id) if matter_id else None,
            "record_reference": record_reference,
            "link": link,
        },
    )


def raise_for_role(
    session: Session,
    *,
    role: str,
    entity: str,
    kind: str,
    title: str,
    body: str | None = None,
    target: Target | None = None,
    href: str | None = None,
    reference: str | None = None,
) -> int:
    """Put a message in the bell of everyone who holds a role in this entity.

    For work that belongs to a job rather than to a person. A DPIA arriving for
    assessment is the data protection officer's, whoever that is this month,
    and addressing it to a name that was right when the code was written is how
    a submission sits unread while somebody is on leave.
    """
    from app.db.models.organisation import User, UserEntity

    recipients = session.execute(
        select(User)
        .join(UserEntity, UserEntity.user_id == User.id)
        .where(
            User.roles.any(role),
            UserEntity.entity_code == entity,
            User.active.is_(True),
        )
        .distinct()
    ).scalars()

    raised = 0
    for person in recipients:
        if raise_in_app(
            session,
            recipient_id=person.id,
            entity=entity,
            kind=kind,
            title=title,
            body=body,
            target=target,
            href=href,
            reference=reference,
        ):
            raised += 1
    return raised


def raise_in_app(
    session: Session,
    *,
    recipient_id: uuid.UUID | None,
    entity: str,
    kind: str,
    title: str,
    body: str | None = None,
    target: Target | None = None,
    href: str | None = None,
    reference: str | None = None,
    matter_id: uuid.UUID | None = None,
) -> Notification | None:
    """Put a message in one person's bell.

    Deliberately not routed through the outbox. The outbox carries mail to an
    external connector and can be refused, deferred or switched off; this stays
    inside the platform and is what the person sees when they next open it.
    Both are raised together where an event matters enough to leave the
    building, so the in-app record survives a connector that is unavailable.

    An event with no identified recipient writes nothing. A notification with
    nobody to read it is a row that accumulates and is never cleared. Its kind
    decides whether it stays outstanding until the work is done; ``href`` is
    only for the rare link with no record behind it.
    """
    if recipient_id is None:
        return None

    # The timestamps are set here rather than left to the column defaults, and
    # that is load-bearing rather than tidiness. A server default makes
    # SQLAlchemy add RETURNING to fetch it back, and Postgres applies the read
    # policy to a row an INSERT returns. The read policy on this table is
    # narrowed to the recipient, which is the point of it, so writing a
    # notification addressed to somebody else was refused at the read rather
    # than at the write. Supplying every value means there is nothing to
    # return, and the strict read policy stays exactly as strict.
    stamp = datetime.now(UTC)
    record = Notification(
        id=uuid.uuid4(),
        created_at=stamp,
        updated_at=stamp,
        recipient_id=recipient_id,
        entity=entity,
        kind=kind,
        title=title,
        body=body,
        href=target.href if target else href,
        reference=reference,
        matter_id=matter_id,
        target_type=target.type if target else None,
        target_id=target.id if target else None,
        tab=target.tab if target else None,
        section=target.section if target else None,
        action_required=kind in ACTION_KINDS,
    )
    session.add(record)
    return record

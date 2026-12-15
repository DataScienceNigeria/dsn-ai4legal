"""Approval routing and electronic execution, M07."""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, File, Form, Header, Request, UploadFile
from sqlalchemy import select

from app.core import access, assignment, audit
from app.core.assignment import Assigned
from app.core.config import settings
from app.core.deps import AnonDb, CurrentUser, Db
from app.core.errors import Conflict, Forbidden, NotFound, Refused, ValidationFailed
from app.core.portal import is_legal, shaped
from app.core.security import verify_webhook
from app.db.models.contract import (
    Approval,
    Contract,
    SignatureRequest,
)
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.library import TemplateVersion
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.domain import terms
from app.domain.enums import (
    CONFIRMING_ROLES,
    ApprovalDecision,
    DocumentType,
    MatterState,
    Role,
)
from app.schemas.common import Ack
from app.schemas.matters import (
    ApprovalDecisionRequest,
    ApprovalOut,
    AwaitingDecision,
    SignatureOut,
    SignatureRequestCreate,
)
from app.schemas.portal import PortalAwaitingDecision, PortalDecision
from app.services import approvals as service
from app.services import (
    counterparty_route,
    document_review,
    external_copy,
    notifications,
    party_details,
    requested_changes,
    storage,
)
from app.services import execution as execution_service
from app.services import signature as signature_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["approvals"])


def _interested(db, matter: Matter, document: Document | None) -> set[uuid.UUID]:
    """Whoever asked for this matter or wrote this draft.

    None of them may approve it, except the requester confirming their own
    request, which is a business confirmation rather than an approval.
    """
    people = {matter.requester_id}
    if matter.request_id:
        from app.db.models.intake import Request as RequestRecord

        request = db.get(RequestRecord, matter.request_id)
        if request is not None:
            people.add(request.requester_id)
    if document is not None:
        people.add(document.generated_by_id)
    return {person for person in people if person is not None}


def _resolve_approver(db, entity: str, excluded: set[uuid.UUID]):
    def resolve(step: dict) -> uuid.UUID | None:
        named = step.get("user_id")
        if named:
            return uuid.UUID(named)
        role = step.get("role")
        if not role:
            return None
        for user in db.execute(
            select(User).where(User.active.is_(True)).order_by(User.name)
        ).scalars():
            if user.id in excluded:
                continue
            if role in (user.roles or []) and entity in user.entity_codes:
                return user.id
        return None

    return resolve


def _refuse_counterparty_paper(
    document: Document, act: str, instead: str, revision_allowed: bool = False
) -> None:
    """Their paper is evidence, not our position.

    Nothing in it came from an approved clause, so approving or executing it
    would bind the organisation to wording no clause owner ever cleared. The
    review compares it; everything else refuses it.
    """
    if document.document_type == DocumentType.COUNTERPARTY.value:
        raise Refused(
            f"Counterparty paper cannot be {act}.",
            [
                f"{document.name} is their draft, held for comparison against the "
                f"playbook. Generate our own document from an approved template and "
                f"{instead}.",
                *(
                    [
                        "Or create a DSN revision of their paper, mark it up in Google Drive, "
                        "and route the revision once every playbook finding is resolved."
                    ]
                    if revision_allowed
                    else []
                ),
            ],
        )
    if document.document_type == DocumentType.DSN_REVISION.value and not revision_allowed:
        raise Refused(
            f"A DSN revision of counterparty paper cannot be {act} here.",
            [
                f"{document.name} is our markup of their paper. It can be routed for "
                "approval; signature and execution of counterparty-based documents are "
                "handled outside the platform for now."
            ],
        )


@router.post("/matters/{matter_id}/approvals", status_code=201, dependencies=[Assigned])
def open_approvals(
    matter_id: uuid.UUID,
    payload: SignatureRequestCreate,
    db: Db,
    principal: CurrentUser,
) -> list[ApprovalOut]:
    """Route a document for approval. Approval binds to its content hash."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    document = db.get(Document, payload.document_id)
    if matter is None or document is None or document.matter_id != matter.id:
        raise NotFound("That matter or document was not found.")
    _refuse_counterparty_paper(
        document, "routed for approval", "route that instead", revision_allowed=True
    )
    party_details.refuse_if_flagged(document, "open approvals")
    counterparty_route.refuse_unready_revision(db, document, "routed for approval")
    document_review.refuse_unaccepted_ai_draft(document, "open approvals")
    document_review.refuse_unreviewed(db, document, "open approvals")
    unfrozen = document
    document = _freeze_from_drive(db, document, principal)
    if document is not unfrozen:
        counterparty_route.refuse_unready_revision(db, document, "routed for approval")
    _refuse_broken_structure(document, "routed for approval")

    if document.immutable or document.document_type == DocumentType.EXECUTED.value:
        # Approval comes before execution, so an executed copy has nothing left
        # to approve. Opening a chain on one would invite somebody to decide
        # about an agreement that has already been signed, and record their
        # decision as though it had governed anything.
        raise Conflict(
            f"{document.name} is the executed copy. Approval happens before execution, "
            "so there is nothing here left to decide."
        )

    existing = list(
        db.execute(
            select(Approval).where(
                Approval.matter_id == matter.id,
                Approval.document_hash == document.content_hash,
                Approval.decision != ApprovalDecision.INVALIDATED.value,
            )
        ).scalars()
    )
    if existing:
        raise Conflict("This document hash is already in an approval chain.")

    request_type = matter.request_type_id
    agreement_type = "other"
    request_type_code = None
    if request_type:
        from app.db.models.intake import RequestType

        record = db.get(RequestType, request_type)
        if record:
            agreement_type = record.agreement_type
            request_type_code = record.code

    drafter = db.get(User, document.generated_by_id) if document.generated_by_id else None

    # Sections 8 and 9 of the guide. Both derived rather than asked for: a
    # matter that names an amount moves money, and one that appoints a supplier
    # for money runs through Procurement. Asking Legal to tick a box for each
    # would put the routing in the hands of whoever is in a hurry.
    value = float(matter.value_amount) if matter.value_amount else None
    has_value = bool(value and value > 0)

    context = service.ChainContext(
        entity=matter.entity,
        agreement_type=agreement_type,
        risk_tier=matter.risk_tier,
        value_amount=value,
        privacy_flag=matter.privacy_flag,
        requester_id=matter.requester_id,
        drafter_id=document.generated_by_id,
        drafter_is_head=bool(drafter and Role.HEAD_OF_LEGAL.value in (drafter.roles or [])),
        counterparty_paper=document.document_type
        in (DocumentType.COUNTERPARTY.value, DocumentType.DSN_REVISION.value),
        has_value=has_value,
        procurement_route=has_value and agreement_type in service.PROCUREMENT_TYPES,
        finance_reasons=terms.finance_reasons(
            terms.values_of(matter), request_type_code, matter.agreement_type or agreement_type
        ),
    )
    name, steps, notes = service.derive_chain(context)
    created = service.open_chain(
        db,
        matter_id=matter.id,
        document_id=document.id,
        document_hash=document.content_hash,
        name=name,
        steps=steps,
        notes=notes,
        resolve_approver=_resolve_approver(
            db, matter.entity, _interested(db, matter, document)
        ),
    )
    for approval in created:
        db.add(approval)
    db.flush()

    matter.status = MatterState.IN_APPROVAL.value
    matter.next_action = f"Approval: {name}"

    for approval in service.current_step(created):
        approver = db.get(User, approval.approver_id) if approval.approver_id else None
        if approver:
            notifications.notify(
                db,
                connector_code="notification_channel",
                recipients=[approver.work_email],
                subject=(
                    f"A draft is waiting on you, {matter.number}"
                    if approval.approver_role == "requester"
                    else f"Approval needed on {matter.number}"
                ),
                body=(
                    # The requester is not reading a hash. They are being asked
                    # whether the draft is the arrangement they asked for, and
                    # a message about novel clause counts tells them nothing
                    # about that.
                    f"Legal has prepared a draft for {matter.number}. Open My requests "
                    "in the portal to read it and confirm it is what you asked for."
                    if approval.approver_role == "requester"
                    else (
                        f"{approval.step_name} on {matter.number}.\n"
                        f"Document hash {document.content_hash[:16]}.\n"
                        f"Novel clauses: {document.novel_clause_count}.\n"
                        "Action requires authenticated single sign-on."
                    )
                ),
                record_reference=matter.number,
                matter_id=matter.id,
                target=_approver_target(approval, matter),
            )
            notifications.raise_in_app(
                db,
                recipient_id=approver.id,
                entity=matter.entity,
                kind="approval_waiting",
                title=f"{approval.step_name} on {matter.number}",
                body=(
                    "Legal has prepared a draft. Read it and confirm it is what you asked for."
                    if approval.approver_role == "requester"
                    else (
                        f"Bound to {document.content_hash[:12]}. "
                        f"{document.novel_clause_count} novel clauses."
                    )
                ),
                target=_approver_target(approval, matter),
                reference=matter.number,
                matter_id=matter.id,
            )

    audit.record(
        db,
        action="approval_chain_opened",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        related_type="document",
        related_id=str(document.id),
        after_state={
            "chain": name,
            "steps": [step["name"] for step in steps],
            "notes": notes,
            "hash": document.content_hash,
        },
    )
    return _decorate(created, db)


def _freeze_from_drive(db, document: Document, principal) -> Document:
    """A draft under review in Drive is routed as Drive holds it now, never as it was.

    A new version is committed before routing goes on, so a refusal that
    follows (broken numbering, say) leaves the pulled copy and its checks on
    the matter for the drafter to see, rather than rolling the pull back.
    """
    from app.api.v1 import documents as document_routes

    if (
        not document.drive_file_id
        or document.document_type != DocumentType.DRAFT.value
        or document_routes.drive_closed_reason(db, document)
    ):
        return document
    frozen = document_routes.pull_latest(db, document, principal, "submit for review")
    if frozen.id != document.id:
        from app.db.session import apply_security_context

        db.commit()
        apply_security_context(
            db,
            user_id=principal.user_id,
            entities=principal.entities,
            roles=principal.roles,
            bypass=False,
        )
    return frozen


def _approver_target(approval: Approval, matter: Matter) -> notifications.Target:
    """Where the person asked to decide goes to decide.

    Only legal staff have the matter page. Finance and Procurement are sent
    their confirmation, and the requester their request, because a link into
    the workspace for a role the workspace turns away lands on nothing.
    """
    section = f"approval-{approval.id}"
    if approval.approver_role == Role.REQUESTER.value and matter.request_id:
        return notifications.Target("portal_draft", matter.request_id, section=section)
    if approval.approver_role in {role.value for role in CONFIRMING_ROLES}:
        return notifications.Target("approval", approval.id, section=section)
    return _matter_approvals(matter, approval)


def _matter_approvals(matter: Matter, approval: Approval) -> notifications.Target:
    return notifications.Target(
        "matter", matter.id, tab="approvals", section=f"approval-{approval.id}"
    )


def _decorate(approvals: list[Approval], db=None) -> list[ApprovalOut]:
    actionable = {a.id for a in service.current_step(approvals)}
    names: dict[uuid.UUID, str] = {}
    if db is not None:
        wanted = {a.approver_id for a in approvals if a.approver_id}
        if wanted:
            names = {
                user.id: user.name
                for user in db.execute(select(User).where(User.id.in_(wanted))).scalars()
            }

    out = []
    for approval in approvals:
        model = ApprovalOut.model_validate(approval)
        model.actionable = approval.id in actionable
        model.approver_name = names.get(approval.approver_id) if approval.approver_id else None
        model.notes = list((approval.chain_snapshot or {}).get("notes", []))
        out.append(model)
    return out


@router.get("/approvals/awaiting")
def awaiting_me(db: Db, principal: CurrentUser) -> list[AwaitingDecision]:
    """The steps that are the caller's to decide now, their own or a delegator's.

    Finance and Procurement have no workspace, so this is the only place
    their part of a chain is reachable. A step behind an undecided earlier one
    is left out: it cannot be decided yet, and listing it invites an answer
    the decision endpoint would refuse.
    """
    caller = uuid.UUID(principal.user_id)
    for_whom = {caller} | set(
        db.execute(select(User.id).where(User.delegating_to(caller))).scalars()
    )
    pending = list(
        db.execute(
            select(Approval).where(
                Approval.approver_id.in_(for_whom),
                Approval.decision == ApprovalDecision.PENDING.value,
                Approval.invalidated_by_event.is_(None),
                Approval.document_id.is_not(None),
            )
        ).scalars()
    )

    out: list[AwaitingDecision] = []
    for matter_id in {approval.matter_id for approval in pending}:
        siblings = list(
            db.execute(select(Approval).where(Approval.matter_id == matter_id)).scalars()
        )
        current = {approval.id for approval in service.current_step(siblings)}
        matter = db.get(Matter, matter_id)
        if matter is None:
            continue
        counterparty = (
            db.get(Counterparty, matter.counterparty_id) if matter.counterparty_id else None
        )
        for approval in pending:
            if approval.matter_id != matter_id or approval.id not in current:
                continue
            document = db.get(Document, approval.document_id)
            if document is None:
                continue
            out.append(
                AwaitingDecision(
                    approval_id=approval.id,
                    step_name=approval.step_name,
                    due_at=approval.due_at,
                    changes_requested=approval.comments,
                    matter_id=matter.id,
                    matter_number=matter.number,
                    matter_title=matter.title,
                    entity=matter.entity,
                    counterparty=counterparty.legal_name if counterparty else None,
                    value_amount=float(matter.value_amount) if matter.value_amount else None,
                    value_currency=matter.value_currency,
                    document_id=document.id,
                    document_name=document.name,
                    document_hash=document.content_hash,
                )
            )
    ordered = sorted(out, key=lambda item: (item.due_at is None, item.due_at))
    if is_legal(principal):
        return ordered
    return shaped(PortalAwaitingDecision, ordered)


@router.get("/matters/{matter_id}/approvals")
def list_approvals(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[ApprovalOut]:
    approvals = list(
        db.execute(
            select(Approval).where(Approval.matter_id == matter_id).order_by(Approval.step_index)
        ).scalars()
    )
    return _decorate(approvals, db)


@router.get("/matters/{matter_id}/signature-requests", response_model=list[SignatureOut])
def list_signature_requests(
    matter_id: uuid.UUID, db: Db, principal: CurrentUser
) -> list[SignatureOut]:
    """Open and closed signature requests on a matter, newest first."""
    return [
        SignatureOut.model_validate(request)
        for request in db.execute(
            select(SignatureRequest)
            .where(SignatureRequest.matter_id == matter_id)
            .order_by(SignatureRequest.created_at.desc())
        ).scalars()
    ]


@router.post("/approvals/{approval_id}/decision")
def decide(
    approval_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    db: Db,
    principal: CurrentUser,
) -> ApprovalOut:
    approval = db.get(Approval, approval_id)
    if approval is None:
        raise NotFound("That approval was not found.")

    matter = db.get(Matter, approval.matter_id)
    siblings = list(
        db.execute(select(Approval).where(Approval.matter_id == approval.matter_id)).scalars()
    )
    if approval.id not in {a.id for a in service.current_step(siblings)}:
        raise Conflict("An earlier step in this chain is still outstanding.")

    caller = uuid.UUID(principal.user_id)
    is_named = approval.approver_id == caller
    is_delegate = False
    if approval.approver_id:
        named = db.get(User, approval.approver_id)
        is_delegate = bool(named and named.active_delegate_id == caller)
    if not (is_named or is_delegate):
        raise Forbidden("This approval step is assigned to someone else.")
    if approval.approver_role != Role.REQUESTER.value and caller in _interested(
        db, matter, db.get(Document, approval.document_id)
    ):
        raise Forbidden(
            "You asked for this matter or wrote this draft, so you cannot approve it. "
            "Nobody approves their own request or their own work."
        )

    # A requester confirming their own request is not exercising a legal
    # authority, so it is not gated on one. The legal lead step is, because
    # it is the sign-off that puts the organisation behind the wording.
    if approval.approver_role == Role.HEAD_OF_LEGAL.value:
        principal.require_step_up(f"Approving {approval.step_name}")

    if (
        payload.decision == ApprovalDecision.CHANGES_REQUESTED.value
        and not (payload.comments or "").strip()
    ):
        raise ValidationFailed(
            "Say what should change.",
            {
                "comments": (
                    "The drafter reads this and works from it, so a change asked for "
                    "without saying what is a message nobody can act on."
                )
            },
        )

    service.record_decision(approval, payload.decision, payload.comments, caller)
    notifications.resolve(db, kinds=["approval_waiting"], section=f"approval-{approval.id}")
    if payload.decision == ApprovalDecision.REJECTED.value:
        for sibling in siblings:
            if sibling.decision == ApprovalDecision.PENDING.value:
                notifications.resolve(
                    db, kinds=["approval_waiting"], section=f"approval-{sibling.id}"
                )

    if payload.decision == ApprovalDecision.CHANGES_REQUESTED.value and matter:
        # Back to drafting, and the step stays open. They have not decided
        # about this document; they have said this is not the document to
        # decide about. Their approval resumes when a new draft supersedes
        # this hash, which invalidates the chain and opens a fresh one.
        matter.status = MatterState.DRAFTING.value
        matter.next_action = f"Changes asked for at {approval.step_name}"
    elif payload.decision == ApprovalDecision.REJECTED.value and matter:
        matter.status = MatterState.IN_REVIEW.value
        matter.next_action = f"Rejected at {approval.step_name}"
    elif matter and service.fully_approved(siblings, approval.document_hash):
        matter.status = MatterState.AWAITING_SIGNATURE.value
        matter.next_action = "Ready for signature"

    if matter:
        # The lawyer who owns the matter is told what happened to it, and the
        # next approver is told it has reached them. A chain that advances in
        # silence is one somebody has to remember to check.
        notifications.raise_in_app(
            db,
            recipient_id=matter.responsible_lawyer_id,
            entity=matter.entity,
            kind="approval_decided",
            title=f"{approval.step_name} {payload.decision} on {matter.number}",
            body=payload.comments or matter.next_action,
            target=_matter_approvals(matter, approval),
            reference=matter.number,
            matter_id=matter.id,
        )
        if payload.decision == ApprovalDecision.APPROVED.value:
            for following in service.current_step(siblings):
                if following.id == approval.id or following.approver_id is None:
                    continue
                notifications.raise_in_app(
                    db,
                    recipient_id=following.approver_id,
                    entity=matter.entity,
                    kind="approval_waiting",
                    title=f"{following.step_name} on {matter.number}",
                    body=(
                        "Legal has prepared a draft. Read it and confirm it is what you asked for."
                        if following.approver_role == "requester"
                        else f"{approval.step_name} has approved. This step is now yours."
                    ),
                    target=_approver_target(following, matter),
                    reference=matter.number,
                    matter_id=matter.id,
                )

    audit.record(
        db,
        action="approval_decided",
        object_type="approval",
        object_id=str(approval.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity if matter else None,
        matter_id=matter.id if matter else approval.matter_id,
        principal=principal,
        reason=payload.comments,
        after_state={
            "decision": payload.decision,
            "hash": approval.document_hash,
            "delegate": is_delegate,
        },
    )
    decided = _decorate([approval], db)[0]
    if is_legal(principal):
        return decided
    return shaped(PortalDecision, decided)


EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SIGNER_PARTIES = ("us", "counterparty")
MAX_SIGNERS = 20


def _check_signers(db, matter: Matter, document: Document, signers: list[dict]) -> None:
    """Who may sign, checked before anything is sent.

    Our side signs through the Head of Legal, a member of Management, or
    somebody holding a live delegation for this exact version. The
    counterparty's signers are theirs to choose.
    """
    from app.api.v1.signing_delegations import SIGNING_ROLES, live_delegates

    errors: dict[str, str] = {}
    if not signers:
        errors["signers"] = "Add at least one signer."
    elif len(signers) > MAX_SIGNERS:
        errors["signers"] = f"A signature request takes at most {MAX_SIGNERS} signers."
    delegates = live_delegates(db, document)
    ours = 0
    for index, signer in enumerate(signers[:MAX_SIGNERS]):
        key = f"signers.{index}"
        if not isinstance(signer, dict):
            errors[key] = "Each signer needs a name, an email and a party."
            continue
        name = str(signer.get("name") or "").strip()
        email = str(signer.get("email") or "").strip().lower()
        party = signer.get("party") or "counterparty"
        if not 2 <= len(name) <= 200:
            errors[f"{key}.name"] = "Give the signer's full name."
        if not EMAIL_SHAPE.match(email) or len(email) > 320:
            errors[f"{key}.email"] = "Give a valid email address."
        if party not in SIGNER_PARTIES:
            errors[f"{key}.party"] = "Choose us or counterparty."
        if party != "us" or f"{key}.email" in errors:
            continue
        ours += 1
        person = db.execute(select(User).where(User.work_email == email)).scalar_one_or_none()
        allowed = (
            person is not None
            and person.active
            and matter.entity in person.entity_codes
            and (bool(SIGNING_ROLES & set(person.roles or [])) or person.id in delegates)
        )
        if not allowed:
            errors[f"{key}.email"] = (
                "Our side signs through the Head of Legal, a member of Management or "
                "somebody with a signing delegation for this version."
            )
    if signers and ours == 0 and not errors:
        errors["signers"] = "Add at least one signer for our side."
    if errors:
        raise ValidationFailed("The signers cannot be accepted.", errors)


@router.post("/signature/requests", response_model=SignatureOut, status_code=201)
def request_signature(
    payload: SignatureRequestCreate, db: Db, principal: CurrentUser
) -> SignatureOut:
    """A signature request cannot be issued for an unapproved hash."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    principal.require_step_up("issue a signature request")

    document = db.get(Document, payload.document_id)
    if document is None:
        raise NotFound("That document was not found.")
    assignment.ensure_assigned(db, principal, document.matter_id)
    _refuse_counterparty_paper(document, "sent for signature", "send that instead")
    party_details.refuse_if_flagged(document, "request signatures")
    document_review.refuse_unaccepted_ai_draft(document, "request signatures")
    document_review.refuse_unreviewed(db, document, "request signatures")
    requested_changes.refuse_signature_while_open(db, document.matter_id)

    approvals = list(
        db.execute(select(Approval).where(Approval.matter_id == document.matter_id)).scalars()
    )
    service.assert_signable(approvals, document.content_hash)
    _refuse_broken_structure(document, "sent for signature")
    _refuse_unfinished_copy(db, document)

    matter = db.get(Matter, document.matter_id)
    service.assert_budget_cleared(approvals, document.content_hash, matter.finance_budget_status)
    _check_signers(db, matter, document, payload.signers)

    # The provider receives the rendered document rather than a template
    # reference, so what the counterparty signs is the copy whose hash the
    # approval bound to.
    provider = signature_service.selected()
    try:
        issued = provider.issue(
            document.name,
            document.content_hash,
            payload.signers,
            _render_for_signature(document),
        )
    except signature_service.ProviderRefused as exception:
        raise Conflict(str(exception)) from exception

    request = SignatureRequest(
        matter_id=document.matter_id,
        document_id=document.id,
        document_hash=document.content_hash,
        provider=issued.provider,
        external_reference=issued.external_reference,
        signers=payload.signers,
        status="sent",
        requested_by_id=uuid.UUID(principal.user_id),
    )
    db.add(request)
    db.flush()

    if matter:
        matter.status = MatterState.AWAITING_SIGNATURE.value
        matter.next_action = "Awaiting signature"

    audit.record(
        db,
        action="signature_requested",
        object_type="signature_request",
        object_id=request.external_reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity if matter else None,
        after_state={
            "hash": document.content_hash,
            "signers": len(payload.signers),
            "provider": issued.provider,
            "detail": issued.detail,
        },
    )
    db.flush()
    return SignatureOut.model_validate(request)


@router.post("/signature/requests/{request_id}/cancel")
def cancel_signature(request_id: uuid.UUID, reason: str, db: Db, principal: CurrentUser) -> Ack:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    request = db.get(SignatureRequest, request_id)
    if request is None:
        raise NotFound("That signature request was not found.")
    if request.status == "completed":
        raise Conflict("That signature request is already complete.")

    provider = signature_service.PROVIDERS.get(request.provider)
    if provider is None:
        withdrawn = (
            f"It was sent through {request.provider}, which is no longer connected, "
            "so it may still be live there and need withdrawing by hand."
        )
    else:
        withdrawn = provider.cancel(request.external_reference or "", reason)

    request.status = "cancelled"
    request.cancelled_reason = reason

    audit.record(
        db,
        action="signature_cancelled",
        object_type="signature_request",
        object_id=request.external_reference or str(request.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"reason": reason, "provider": request.provider},
    )
    return Ack(message=f"The signature request is cancelled. {withdrawn}")


@router.post("/webhooks/signature")
async def signature_webhook(
    http_request: Request,
    db: AnonDb,
    x_signature: str = Header(default=""),
) -> Ack:
    """Webhooks are signed and replay-protected (PRD section 12.1).

    An unsigned callback, or one whose signature does not verify against the
    platform's key, is refused whichever provider it claims to be from.
    """
    body = await http_request.body()
    if not (x_signature and verify_webhook(body, x_signature)):
        raise Forbidden("The webhook signature did not verify.")
    payload = json.loads(body)
    reference = payload.get("external_reference")
    request = db.execute(
        select(SignatureRequest).where(SignatureRequest.external_reference == reference)
    ).scalar_one_or_none()
    if request is None:
        raise NotFound("That signature request was not found.")
    if request.status == "completed":
        return Ack(message="Already recorded.")

    request.status = "completed"
    request.completed_at = datetime.now(UTC)
    request.audit_certificate = payload.get("certificate", {})

    _archive(db, request, payload.get("certificate", {}))

    return Ack(message="Execution recorded and the agreement archived.")


def _refuse_broken_structure(document: Document, act: str) -> None:
    """Numbering and references that do not hold together stop approval and signature."""
    from app.services import structure_checks

    problems = structure_checks.blocking_failures(document.consistency_checks)
    if problems:
        raise Refused(
            f"{document.name} cannot be {act} until its numbering and references are "
            "corrected.",
            problems,
        )


def _refuse_unfinished_copy(db, document: Document) -> None:
    """Nothing goes for signature with a blank, a drafting note or a missing value."""
    from app.services import template_check

    version = (
        db.execute(
            select(TemplateVersion).where(
                TemplateVersion.reference == document.template_version_ref
            )
        ).scalar_one_or_none()
        if document.template_version_ref
        else None
    )
    declared = [item for item in (version.variables if version else []) if item.get("source")]
    problems = template_check.execution_problems(
        document.blocks or [], declared, document.input_values or {}
    )
    if problems:
        raise Refused(
            "This copy is not ready to sign. Correct it and generate it again.", problems
        )


def _internal_file(document: Document) -> bytes | None:
    if document.storage_key:
        try:
            return storage.store.get(document.storage_key)
        except Exception:
            logger.exception("The stored document could not be read for signature.")
            return None
    try:
        from app.services.generation import GeneratedBlock, GenerationResult, render_docx

        result = GenerationResult(
            blocks=[
                GeneratedBlock(
                    key=block["key"],
                    number=block["number"],
                    heading=block["heading"],
                    text=block["text"],
                    provenance=block["provenance"],
                    source_reference=block.get("source_reference"),
                )
                for block in document.blocks
            ],
            values=document.input_values,
            checks=[],
            content_hash=document.content_hash,
            template_reference=document.template_version_ref or "",
            clause_references=document.clause_versions,
        )
        return render_docx(result, document.name)
    except Exception:
        logger.exception("The document could not be rendered for signature.")
        return None


def _render_for_signature(document: Document) -> bytes | None:
    """The external copy of the document, the one the counterparty sees and signs.

    A provider that cannot be given the exact wording gets nothing, because
    sending it something else would break the tie between what was approved
    and what was signed. A Word file goes out with its internal drafting
    material removed; a copy that cleaning would have changed is refused.
    """
    data = _internal_file(document)
    if data is None or not data.startswith(b"PK"):
        return data
    try:
        return external_copy.make(data).data
    except external_copy.ExternalCopyFailed as exc:
        raise Refused(
            "The external copy could not be prepared for signature.", [str(exc)]
        ) from exc


def _fetch_signed(certificate: dict) -> tuple[bytes | None, bytes | None]:
    """The signed PDF and its certificate of completion, pulled back here.

    Held rather than linked. The platform is the authoritative archive, and an
    archive that is a link into somebody else's service is an archive until
    that service is retired, reconfigured or its signed URL expires. The
    signature is only visible on the PDF the service stamped: our own blocks
    are the unsigned text they were before anybody signed anything.
    """

    def pull(url: str | None) -> bytes | None:
        if not url:
            return None
        try:
            response = httpx.get(url, timeout=120.0, follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("The signed copy could not be fetched from %s: %s", url, exc)
            return None
        return response.content

    return pull(certificate.get("signed_url")), pull(certificate.get("certificate_url"))


def _archive(db, request: SignatureRequest, certificate: dict) -> Contract:
    """On completion the executed copy becomes the authoritative record."""
    document = db.get(Document, request.document_id)
    matter = db.get(Matter, request.matter_id)

    signed, completion = _fetch_signed(certificate)
    if signed:
        certificate = {**certificate, "stored_bytes": len(signed)}
    else:
        logger.warning(
            "No signed copy was stored for %s. The record says executed and the "
            "signed document is only at the signing service.",
            matter.number,
        )

    if completion:
        key = storage.entity_key(
            matter.entity, f"executed/{matter.number}/{document.content_hash[:16]}-certificate.pdf"
        )
        storage.store.put_immutable(key, completion, "application/pdf")
        certificate = {**certificate, "certificate_key": key}

    signing_date = None
    raw_completed = certificate.get("completed_at")
    if raw_completed:
        try:
            signing_date = datetime.fromisoformat(str(raw_completed).replace("Z", "+00:00")).date()
        except ValueError:
            signing_date = None
    signers = request.signers or []
    names = [s.get("name") for s in signers if isinstance(s, dict) and s.get("name")]

    contract = execution_service.create_executed_record(
        db,
        matter=matter,
        approved_document=document,
        executed_file=signed,
        executed_filename="signed.pdf",
        executed_mime="application/pdf",
        signing_date=signing_date or datetime.now(UTC).date(),
        signatories=names,
        recorded_by=None,
        source="signature_service",
        certificate=certificate,
    )
    request.contract_id = contract.id
    return contract


def _read_signed_file(signed_file) -> tuple[bytes, str, str]:
    if signed_file is None:
        return b"", "signed.pdf", "application/pdf"
    if isinstance(signed_file, bytes):
        return signed_file, "signed.pdf", "application/pdf"
    filename = getattr(signed_file, "filename", None) or "signed.pdf"
    content_type = getattr(signed_file, "content_type", None) or "application/pdf"
    raw = getattr(signed_file, "file", signed_file)
    try:
        raw.seek(0)
    except Exception:
        pass
    data = raw.read()
    if isinstance(data, str):
        data = data.encode()
    return data or b"", filename, content_type


@router.post("/matters/{matter_id}/execute-wet-ink", dependencies=[Assigned])
def wet_ink(
    matter_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    approved_document_id: Annotated[uuid.UUID | None, Form()] = None,
    signed_file: Annotated[UploadFile | None, File()] = None,
    signature_date: Annotated[date | None, Form()] = None,
    signatories: Annotated[str | None, Form()] = None,
    reason: Annotated[str | None, Form()] = None,
):
    """Record an execution signed outside the platform."""
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    if not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    principal.require_step_up("record a wet-ink execution")

    document = db.get(Document, approved_document_id) if approved_document_id else None
    if document is None or document.matter_id != matter.id:
        raise NotFound("That matter or document was not found.")
    _refuse_counterparty_paper(document, "recorded as executed", "record that instead")
    party_details.refuse_if_flagged(document, "record an execution")
    document_review.refuse_unaccepted_ai_draft(document, "record an execution")
    if document.document_type == DocumentType.EXECUTED.value:
        raise Conflict("That document has already been recorded as executed.")

    approvals = list(
        db.execute(select(Approval).where(Approval.matter_id == matter.id)).scalars()
    )
    service.assert_signable(approvals, document.content_hash)

    errors: dict[str, str] = {}
    data, filename, content_type = _read_signed_file(signed_file)
    if not data:
        errors["signed_file"] = "Upload the signed file."
    else:
        sniffed = storage.sniff(data)
        allowed = {
            "application/pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }
        if sniffed not in allowed:
            errors["signed_file"] = "The signed file must be a PDF or Word document."
        elif len(data) > settings.dsnlai_max_upload_mb * 1024 * 1024:
            errors["signed_file"] = (
                f"The file is larger than the {settings.dsnlai_max_upload_mb} MB limit."
            )
        else:
            clean, scan_detail = storage.scan_upload(data)
            if not clean:
                audit.record_refusal(
                    action="upload_quarantined",
                    object_type="matter",
                    object_id=matter.number,
                    actor_id=principal.user_id,
                    actor_label=principal.name,
                    entity=matter.entity,
                    detail=scan_detail,
                )
                errors["signed_file"] = scan_detail
            content_type = sniffed

    today = datetime.now(ZoneInfo("Africa/Lagos")).date()
    if signature_date is None:
        errors["signature_date"] = "Give the signature date."
    elif signature_date > today:
        errors["signature_date"] = "The signature date cannot be in the future."
    elif matter.created_at is not None and signature_date < matter.created_at.date():
        errors["signature_date"] = "The signature date cannot be before the matter was opened."

    if isinstance(signatories, list):
        names = [str(item).strip() for item in signatories]
    else:
        names = [line.strip() for line in (signatories or "").splitlines() if line.strip()]
    if not (1 <= len(names) <= 20):
        errors["signatories"] = "Name between 1 and 20 signatories, one per line."
    elif any(not (2 <= len(name) <= 200) for name in names):
        errors["signatories"] = "Each signatory name must be between 2 and 200 characters."

    clean_reason = (reason or "").strip()
    if not (10 <= len(clean_reason) <= 2000):
        errors["reason"] = "Give a reason between 10 and 2000 characters."

    if errors:
        raise ValidationFailed("This wet-ink execution cannot be recorded.", errors)

    contract = execution_service.create_executed_record(
        db,
        matter=matter,
        approved_document=document,
        executed_file=data,
        executed_filename=filename,
        executed_mime=content_type,
        signing_date=signature_date,
        signatories=names,
        recorded_by=principal,
        source="wet_ink",
        certificate={"signatories": names},
    )
    contract.executed_outside_platform = True
    contract.execution_reason = clean_reason
    db.flush()

    from app.api.v1.contracts import _decorate

    return _decorate(db, contract)

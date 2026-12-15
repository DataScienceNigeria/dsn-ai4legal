"""Plain language descriptions for audit events.

One sentence per event. Raw UUIDs and digests never appear in a sentence.
References are resolved in one batch per request by resolve_references.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I
)
HEX_RE = re.compile(r"^[0-9a-f]{32,}$", re.I)

OBJECT_NOUNS = {
    "matter": "the matter",
    "document": "a document",
    "contract": "the agreement",
    "approval": "an approval step",
    "review_finding": "a review finding",
    "generation_finding": "a generation finding",
    "signature_request": "a signature request",
    "capability": "the capability",
    "clause": "a clause",
    "clause_version": "a clause version",
    "template": "a template",
    "template_version": "a template version",
    "version": "a version",
    "counterparty": "a counterparty",
    "app_user": "a user account",
    "user": "a user account",
    "request": "a request",
    "obligation": "an obligation",
    "playbook": "a playbook",
    "access_refused": "an access attempt",
}

WORDS = {
    "authenticated": "signed in",
    "matter_created": "created the matter",
    "document_generated": "generated a document",
}


def _is_uuid(value: Any) -> bool:
    return bool(value and UUID_RE.match(str(value)))


def _is_raw_id(value: Any) -> bool:
    text = str(value or "")
    return not text or bool(UUID_RE.match(text)) or bool(HEX_RE.match(text))


def _state(event: Any, key: str) -> Any:
    after = getattr(event, "after_state", None) or {}
    before = getattr(event, "before_state", None) or {}
    if isinstance(after, dict) and after.get(key) is not None:
        return after.get(key)
    if isinstance(before, dict):
        return before.get(key)
    return None


def _reason(event: Any) -> str | None:
    reason = getattr(event, "reason", None)
    if reason:
        return str(reason).strip()
    found = _state(event, "reason")
    if found:
        return str(found).strip()
    return None


def _actor(event: Any) -> str:
    label = str(getattr(event, "actor_label", "") or "").strip()
    return label or "Someone"


def resolve_references(session, events) -> dict[str, dict[str, str]]:
    """One batch lookup per table for a whole page of events."""
    events = list(events)
    refs: dict[str, dict[str, str]] = {
        "matter": {},
        "document": {},
        "document_version": {},
        "contract": {},
        "approval_matter": {},
        "finding_matter": {},
        "finding_document": {},
        "object_matter": {},
    }
    if not events:
        return refs

    def ids(predicate) -> list[uuid.UUID]:
        out: list[uuid.UUID] = []
        seen: set[str] = set()
        for event in events:
            value = predicate(event)
            if _is_uuid(value) and str(value) not in seen:
                seen.add(str(value))
                out.append(uuid.UUID(str(value)))
        return out

    from sqlalchemy import select

    from app.db.models.contract import Approval, Contract
    from app.db.models.document import Document, ReviewFinding
    from app.db.models.matter import Matter

    matter_ids = ids(lambda e: getattr(e, "matter_id", None))
    matter_ids += [
        item
        for item in ids(
            lambda e: e.object_id
            if getattr(e, "object_type", "") == "matter" and _is_uuid(e.object_id)
            else None
        )
        if item not in matter_ids
    ]
    document_ids = ids(
        lambda e: e.object_id if getattr(e, "object_type", "") == "document" else None
    )
    document_ids += [
        item
        for item in ids(
            lambda e: e.related_id
            if getattr(e, "related_type", "") == "document"
            else None
        )
        if item not in document_ids
    ]
    contract_ids = ids(
        lambda e: e.object_id if getattr(e, "object_type", "") == "contract" else None
    )
    contract_ids += [
        item
        for item in ids(
            lambda e: e.related_id
            if getattr(e, "related_type", "") == "contract"
            else None
        )
        if item not in contract_ids
    ]
    approval_ids = ids(
        lambda e: e.object_id if getattr(e, "object_type", "") == "approval" else None
    )
    finding_ids = ids(
        lambda e: e.object_id if getattr(e, "object_type", "") == "review_finding" else None
    )

    extra_matter_ids: list[uuid.UUID] = []

    if document_ids:
        for doc in session.execute(
            select(Document).where(Document.id.in_(document_ids))
        ).scalars():
            refs["document"][str(doc.id)] = doc.name or "a document"
            refs["document_version"][str(doc.id)] = str(doc.version or 1)
            if doc.matter_id:
                refs["object_matter"][str(doc.id)] = str(doc.matter_id)
                if doc.matter_id not in matter_ids and doc.matter_id not in extra_matter_ids:
                    extra_matter_ids.append(doc.matter_id)
    if contract_ids:
        for row in session.execute(
            select(Contract).where(Contract.id.in_(contract_ids))
        ).scalars():
            refs["contract"][str(row.id)] = row.reference or "the agreement"
            if row.matter_id:
                refs["object_matter"][str(row.id)] = str(row.matter_id)
                if row.matter_id not in matter_ids and row.matter_id not in extra_matter_ids:
                    extra_matter_ids.append(row.matter_id)
    if approval_ids:
        for row in session.execute(
            select(Approval).where(Approval.id.in_(approval_ids))
        ).scalars():
            if row.matter_id:
                refs["approval_matter"][str(row.id)] = str(row.matter_id)
                refs["object_matter"][str(row.id)] = str(row.matter_id)
                if row.matter_id not in matter_ids and row.matter_id not in extra_matter_ids:
                    extra_matter_ids.append(row.matter_id)
    if finding_ids:
        for row in session.execute(
            select(ReviewFinding).where(ReviewFinding.id.in_(finding_ids))
        ).scalars():
            refs["finding_matter"][str(row.id)] = str(row.matter_id)
            refs["object_matter"][str(row.id)] = str(row.matter_id)
            if row.document_id:
                refs["finding_document"][str(row.id)] = str(row.document_id)
            if row.matter_id not in matter_ids and row.matter_id not in extra_matter_ids:
                extra_matter_ids.append(row.matter_id)

    all_matter_ids = matter_ids + extra_matter_ids
    if all_matter_ids:
        for row in session.execute(
            select(Matter).where(Matter.id.in_(all_matter_ids))
        ).scalars():
            refs["matter"][str(row.id)] = row.number

    return refs


class _Ctx:
    def __init__(self, event: Any, refs: dict | None):
        self.event = event
        self.refs = refs or {}
        self.actor = _actor(event)
        self.action = str(getattr(event, "action", "") or "")
        self.object_type = str(getattr(event, "object_type", "") or "")
        self.object_id = getattr(event, "object_id", None)
        self.reason = _reason(event)

    def matter_label(self) -> str | None:
        event = self.event
        matter_id = getattr(event, "matter_id", None)
        if matter_id and self.refs.get("matter", {}).get(str(matter_id)):
            return self.refs["matter"][str(matter_id)]
        if self.object_type == "matter" and not _is_raw_id(self.object_id):
            return str(self.object_id)
        if self.object_type == "approval":
            mid = self.refs.get("approval_matter", {}).get(str(self.object_id))
            if mid and self.refs.get("matter", {}).get(mid):
                return self.refs["matter"][mid]
        if self.object_type == "review_finding":
            mid = self.refs.get("finding_matter", {}).get(str(self.object_id))
            if mid and self.refs.get("matter", {}).get(mid):
                return self.refs["matter"][mid]
        mid = self.refs.get("object_matter", {}).get(str(self.object_id))
        if mid and self.refs.get("matter", {}).get(mid):
            return self.refs["matter"][mid]
        related_id = getattr(event, "related_id", None)
        mid = self.refs.get("object_matter", {}).get(str(related_id))
        if mid and self.refs.get("matter", {}).get(mid):
            return self.refs["matter"][mid]
        return None

    def object_label(self) -> str | None:
        if self.object_type == "matter":
            return self.matter_label()
        if self.object_type == "document":
            label = self.refs.get("document", {}).get(str(self.object_id))
            version = self.refs.get("document_version", {}).get(str(self.object_id))
            if label and version:
                return label
            if label:
                return label
        if self.object_type == "contract":
            label = self.refs.get("contract", {}).get(str(self.object_id))
            if label:
                return label
            if not _is_raw_id(self.object_id):
                return str(self.object_id)
        if self.object_type in {"clause", "template", "clause_version", "template_version"}:
            if not _is_raw_id(self.object_id):
                return str(self.object_id)
        if not _is_raw_id(self.object_id):
            text = str(self.object_id)
            if len(text) <= 64 and " " not in text:
                return text
            if len(text) <= 64:
                return text
        return None

    def noun(self) -> str:
        return OBJECT_NOUNS.get(self.object_type, "a record")

    def related_label(self) -> str | None:
        event = self.event
        rtype = getattr(event, "related_type", None)
        rid = getattr(event, "related_id", None)
        if not rid:
            return None
        if rtype == "document":
            label = self.refs.get("document", {}).get(str(rid))
            version = self.refs.get("document_version", {}).get(str(rid))
            if label and version:
                return f"version {version} of {label}"
            return label
        if rtype == "contract":
            return self.refs.get("contract", {}).get(str(rid)) or (
                None if _is_raw_id(rid) else str(rid)
            )
        return None if _is_raw_id(rid) else str(rid)


def _with_reason(sentence: str, reason: str | None) -> str:
    sentence = sentence.rstrip(".")
    if reason:
        clean = reason.strip().rstrip(".")
        if clean and clean.lower() not in sentence.lower():
            sentence = f"{sentence}: {clean}"
    return sentence + "."


def _human_action(action: str) -> str:
    words = action.replace(".", " ").replace("_", " ").strip()
    return words


def describe(event: Any, references: dict | None = None) -> str:
    ctx = _Ctx(event, references)
    actor = ctx.actor
    action = ctx.action
    obj = ctx.object_label()
    matter = ctx.matter_label()
    reason = ctx.reason
    detail = str(getattr(event, "detail", "") or "").strip()
    decision = _state(event, "decision")
    result = str(getattr(event, "result", "") or "")

    if action == "access_refused":
        who = actor if "@" not in actor else actor.split("@")[0]
        target = matter or obj
        if target and target != who:
            return f"{who} was refused access to {target}."
        return f"{who} was refused access."

    if action in {"authenticated", "authentication_failed", "mfa_failed"}:
        who = actor.split("@")[0] if "@" in actor else actor
        if action == "authenticated":
            return f"{who} signed in."
        if action == "mfa_failed":
            return f"A second factor attempt for {who} failed."
        return f"A sign-in attempt for {who} failed."

    if action == "approval_decided":
        verb = {
            "approved": "approved",
            "rejected": "rejected",
            "changes_requested": "asked for changes to",
        }.get(str(decision or ""), "decided")
        rel = ctx.related_label()
        version = None
        rid = getattr(event, "related_id", None)
        if rid:
            version = ctx.refs.get("document_version", {}).get(str(rid))
        if version and matter:
            base = f"{actor} {verb} version {version} of {matter}"
            if str(decision) == "changes_requested":
                base = f"{actor} requested changes to version {version} of {matter}"
            return _with_reason(base, reason)
        if matter:
            return _with_reason(f"{actor} {verb} an approval step on {matter}", reason)
        return _with_reason(f"{actor} {verb} an approval step", reason)

    if action == "approval_chain_opened":
        target = matter or obj or "the matter"
        return f"{actor} opened an approval chain on {target}."

    if action in {"finding_decided"}:
        verb = {"accepted": "accepted", "rejected": "rejected"}.get(
            str(decision or ""), str(decision or "decided").replace("_", " ")
        )
        base = f"{actor} {verb} a review finding"
        if matter:
            base += f" on {matter}"
        return _with_reason(base, reason)

    if action == "generation_finding_dismissed":
        text = reason or detail
        if text and ": " in text and " dismissed:" in text:
            text = text.split(" dismissed:", 1)[1].strip()
        base = f"{actor} dismissed a review finding"
        if matter:
            base += f" on {matter}"
        return _with_reason(base, text)

    if action in {"document_generated", "counterparty_paper_added", "document_pulled_from_drive"}:
        rel = ctx.related_label()
        ver = ctx.refs.get("document_version", {}).get(str(ctx.object_id))
        label = obj
        if action == "document_generated":
            if label and ver:
                base = f"{actor} generated version {ver} of {label}"
            elif matter:
                base = f"{actor} generated a document on {matter}"
            else:
                base = f"{actor} generated a document"
            return _with_reason(base, reason)
        if action == "document_pulled_from_drive":
            if rel:
                base = f"{actor} pulled {rel} from Drive"
            elif label:
                base = f"{actor} pulled a new version from Drive"
            else:
                base = f"{actor} pulled a new version from Drive"
            if matter and " on " not in base:
                base += f" on {matter}"
            return _with_reason(base, reason)
        if label:
            base = f"{actor} added {label}"
        elif matter:
            base = f"{actor} added counterparty paper on {matter}"
        else:
            base = f"{actor} added counterparty paper"
        return _with_reason(base, reason)

    if action in {"agreement_verified", "agreement_recorded", "agreement_executed"}:
        target = obj or "the agreement"
        verb = {
            "agreement_verified": "verified",
            "agreement_recorded": "recorded",
            "agreement_executed": "recorded the execution of",
        }[action]
        return _with_reason(f"{actor} {verb} {target}", reason)

    if action in {"matter_transition", "matter_transitioned"}:
        before = _state(event, "status")
        after = (getattr(event, "after_state", None) or {}).get("status")
        target = matter or obj or "a matter"
        if before and after:
            return _with_reason(
                f"{actor} moved {target} from "
                f"{str(before).replace('_', ' ')} to "
                f"{str(after).replace('_', ' ')}",
                reason,
            )
        return _with_reason(f"{actor} moved {target} to a new status", reason)

    if action == "legal_hold_changed":
        return _with_reason(
            f"{actor} changed the legal hold on {obj or ctx.noun()}", reason or detail
        )

    if action in {"signature_requested", "signature_cancelled"}:
        verb = (
            "requested a signature for"
            if action == "signature_requested"
            else "cancelled a signature request for"
        )
        target = matter or obj or "a document"
        return _with_reason(f"{actor} {verb} {target}", reason)

    template = TEMPLATES.get(action)
    if template:
        sentence = template.format(
            actor=actor,
            object=obj or ctx.noun(),
            matter=matter or (obj or ctx.noun()),
            reason=reason or "",
            decision=str(decision).replace("_", " ") if decision else "",
            detail=detail,
        )
        sentence = re.sub(r"\s+", " ", sentence).strip()
        if reason and "{reason}" not in template and action not in {
            "user_password_changed",
            "user_password_set",
            "mfa_reset_by_administrator",
        }:
            return _with_reason(sentence, reason)
        return sentence if sentence.endswith(".") else sentence + "."

    if result == "failure":
        return _with_reason(
            f"{actor} {_human_action(action)} on {obj or ctx.noun()} failed", reason or detail
        )

    words = _human_action(action)
    target = obj or ctx.noun()
    if matter and matter != target and not _is_raw_id(obj):
        return _with_reason(f"{actor} {words} {target}", reason)
    if matter and (_is_raw_id(obj) or not obj):
        return _with_reason(f"{actor} {words} {ctx.noun()} on {matter}", reason)
    return _with_reason(f"{actor} {words} {target}", reason)


def describe_many(session, events) -> dict[Any, str]:
    events = list(events)
    refs = resolve_references(session, events)
    out: dict[Any, str] = {}
    for event in events:
        key = getattr(event, "id", None) or id(event)
        out[key] = describe(event, refs)
    return out


TEMPLATES: dict[str, str] = {
    "matter_created": "{actor} created the matter {matter}.",
    "matter_created_from_correspondence": (
        "{actor} created the matter {matter} from correspondence."
    ),
    "matter_renamed": "{actor} renamed the matter {matter}.",
    "matter_updated": "{actor} updated the matter {matter}.",
    "matter_terms_updated": "{actor} updated the terms of the matter {matter}.",
    "matter_reassigned": "{actor} reassigned the matter {matter}.",
    "matter_tier_changed": "{actor} changed the risk tier of the matter {matter}.",
    "matter_restriction_changed": "{actor} changed the restriction on the matter {matter}.",
    "matter_counterparty_linked": "{actor} linked a counterparty to the matter {matter}.",
    "request_transition": "{actor} moved a request to a new status.",
    "request_submitted": "{actor} submitted a request.",
    "request_resubmitted": "{actor} resubmitted a request.",
    "request_edited": "{actor} edited a request.",
    "request_conflict_settled": "{actor} settled a disputed answer on a request.",
    "request_renamed": "{actor} renamed a request.",
    "request_counterparty_linked": "{actor} linked a counterparty to a request.",
    "document_downloaded": "{actor} downloaded {object}.",
    "document_rechecked": "{actor} rechecked {object}.",
    "document_drive_link_saved": "{actor} saved a Drive link on {object}.",
    "document_drive_unchanged": "{actor} checked {object} in Drive and found no change.",
    "draft_read_by_requester": "{actor} read a draft as the requester.",
    "signed_copy_read": "{actor} read a signed copy.",
    "executed_original_read": "{actor} read the executed original of {object}.",
    "external_copy_downloaded": "{actor} downloaded an external copy of {object}.",
    "contract_provenance_read": "{actor} read the provenance of {object}.",
    "attachment_read": "{actor} read an attachment.",
    "attachment_added": "{actor} added an attachment.",
    "evidence_added": "{actor} added evidence.",
    "clause_created": "{actor} created the clause {object}.",
    "clause_retired": "{actor} retired the clause {object}.",
    "clause_restored": "{actor} restored the clause {object}.",
    "clause_version_proposed": "{actor} proposed a new version of the clause {object}.",
    "template_imported": "{actor} imported a template.",
    "template_retired": "{actor} retired the template {object}.",
    "template_restored": "{actor} restored the template {object}.",
    "template_version_proposed": "{actor} proposed a new version of the template {object}.",
    "template_draft_edited": "{actor} edited a template draft.",
    "template_source_rebuilt": "{actor} rebuilt a template source.",
    "version_published": "{actor} published version {object}.",
    "version_submitted": "{actor} submitted version {object} for review.",
    "version_reviewed": "{actor} reviewed version {object}.",
    "version_rejected": "{actor} rejected version {object}.",
    "playbook_published": "{actor} published the playbook {object}.",
    "playbook_retired": "{actor} retired the playbook {object}.",
    "playbook_restored": "{actor} restored the playbook {object}.",
    "review_playbook_changed": "{actor} changed the playbook on the matter {matter}.",
    "proposal_change_added": "{actor} added a change to a proposal.",
    "proposal_replaced": "{actor} replaced a proposal.",
    "approvals_invalidated": "{actor} invalidated approvals on the matter {matter}.",
    "approvals_carried_over": "{actor} carried approvals over on the matter {matter}.",
    "capability_evaluated": "{actor} evaluated the capability {object}.",
    "capability_state_changed": "{actor} changed the state of the capability {object}.",
    "capability_gate_changed": "{actor} changed the gate on the capability {object}.",
    "kpi_baseline_recorded": "{actor} recorded a KPI baseline.",
    "classification_changed": "{actor} changed a classification.",
    "dpia_started": "{actor} started a data protection assessment.",
    "dpia_answers_changed": "{actor} changed answers in a data protection assessment.",
    "dpia_imported": "{actor} imported a data protection assessment.",
    "counterparty_created": "{actor} created a counterparty.",
    "counterparty_updated": "{actor} updated a counterparty.",
    "counterparty_change_flagged_drafts": "{actor} flagged drafts after a counterparty change.",
    "contract_issue_raised": "{actor} raised an issue on {object}.",
    "contract_issue_triaged": "{actor} triaged an issue on {object}.",
    "contract_issue_resolved": "{actor} resolved an issue on {object}.",
    "contract_register_updated": "{actor} updated the register entry for {object}.",
    "contract_change_requested": "{actor} requested a change to {object}.",
    "contract_change_determined": "{actor} determined a change request on {object}.",
    "matter_change_requested": "{actor} requested a change to the matter {matter}.",
    "matter_change_withdrawn": "{actor} withdrew a change request on the matter {matter}.",
    "matter_change_applied": "{actor} applied a requested change on the matter {matter}.",
    "matter_change_declined": "{actor} declined a requested change on the matter {matter}.",
    "contract_closure_opened": "{actor} opened closure for {object}.",
    "agreement_superseded": "{actor} superseded the agreement {object}.",
    "agreement_executed_outside_platform": (
        "{actor} recorded an agreement executed outside the platform."
    ),
    "executed_file_attached": "{actor} attached the executed file to {object}.",
    "document_review_run": "{actor} ran a document review on {object}.",
    "generation_review_run": "{actor} ran a generation review on the matter {matter}.",
    "generation_review_overridden": (
        "{actor} proceeded without the generation review on the matter {matter}."
    ),
    "generation_value_confirmed": "{actor} confirmed a generation value on the matter {matter}.",
    "findings_exported": "{actor} exported findings for the matter {matter}.",
    "document_auto_issued": "{actor} auto-issued a document on the matter {matter}.",
    "auto_issue_refused": "{actor} was refused an auto-issue on the matter {matter}.",
    "counterparty_copy_downloaded": "{actor} downloaded a counterparty copy.",
    "counterparty_copy_sent": "{actor} sent a copy to the counterparty.",
    "counterparty_draft_not_adopted": "{actor} did not adopt a counterparty draft.",
    "dsn_revision_created": "{actor} created a DSN revision.",
    "markup_response_run": "{actor} ran the markup response check.",
    "markup_outcome_confirmed": "{actor} confirmed a markup outcome.",
    "library_workbook_checked": "{actor} checked a library workbook.",
    "library_workbook_applied": "{actor} applied a library workbook.",
    "library_workbook_exported": "{actor} exported a library workbook.",
    "mailbox_approved": "{actor} approved a mailbox message.",
    "mailbox_deactivated": "{actor} deactivated a mailbox.",
    "mail_attachments_stored": "{actor} stored mail attachments.",
    "mail_bodies_reparsed": "{actor} reparsed mail bodies.",
    "restricted_matter_read": "{actor} read a restricted matter.",
    "cross_entity_report_viewed": "{actor} viewed a cross-entity report.",
    "placement_session_opened": "{actor} opened a placement session.",
    "consultant_review_requested": "{actor} requested a consultant review.",
    "consultant_review_returned": "{actor} returned a consultant review.",
    "consultant_review_assessed": "{actor} assessed a consultant review.",
    "user_created": "{actor} created a user account.",
    "user_provisioned": "{actor} provisioned a user account.",
    "user_deprovisioned": "{actor} deprovisioned a user account.",
    "user_password_changed": "{actor} changed their password.",
    "user_password_set": "{actor} set a password for a user account.",
    "organisation_updated": "{actor} updated organisation particulars.",
    "audit_exported": "{actor} exported the audit trail.",
    "export_requested": "{actor} requested an export.",
    "deletion_requested": "{actor} requested a deletion.",
    "deletion_decided": "{actor} decided a deletion request.",
    "deletion_executed": "{actor} executed a deletion.",
    "attachment_refused": "{actor} refused an attachment.",
    "upload_quarantined": "{actor} had an upload quarantined on the matter {matter}.",
    "prompt_injection_detected": "{actor} triggered a prompt injection detection.",
    "conversation_open": "{actor} opened a conversation.",
    "conversation_delete": "{actor} deleted a conversation.",
    "compliance_requirement_added": "{actor} added a compliance requirement.",
    "mfa_enrolled": "{actor} enrolled a second factor.",
    "mfa_enrolment_started": "{actor} started second factor enrolment.",
    "mfa_enrolment_required_at_sign_in": "{actor} was asked to enrol a second factor at sign-in.",
    "mfa_required_at_sign_in": "{actor} was asked for a second factor at sign-in.",
    "mfa_recovery_code_used": "{actor} used a recovery code.",
    "mfa_reset_by_administrator": "An administrator reset the second factor for {object}.",
    "authentication_locked_out": "{actor} was locked out after failed sign-in attempts.",
    "step_up_authentication": "{actor} completed step-up authentication.",
    "step_up_failed": "{actor} failed step-up authentication.",
    "federated_sign_in_refused_no_mfa": (
        "{actor} was refused sign-in because no second factor was reported."
    ),
    "party_details_flagged": "{actor} flagged party detail changes on a draft.",
    "party_details_confirmed": "{actor} confirmed party details on {object}.",
    "quality_sample_reviewed": "{actor} reviewed a quality sample.",
}

"""What the requester's answers proposed, and what Legal confirms at triage.

The requester never classifies an agreement. Their answers propose an
agreement type, sub-type and template; the proposal stays unconfirmed until
Legal accepts the request, and any change Legal makes is recorded beside it.
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.contract import Contract
from app.db.models.intake import Request as RequestRecord
from app.db.models.library import Playbook, Template, TemplateVersion
from app.domain import agreements
from app.domain.enums import VersionStatus
from app.services import executed_agreements

REASON_LIMIT = 500
PLAYBOOK_REASON_MIN = 10
CHANGE_EXISTING = "change_existing"


def _templates(db, entity: str) -> list[Template]:
    rows = db.execute(
        select(Template)
        .where(Template.retired_at.is_(None), Template.entity_applicability.any(entity))
        .order_by(Template.name)
    ).scalars()
    return list(rows)


def published_templates(db, entity: str) -> list[Template]:
    approved = set(
        db.execute(
            select(TemplateVersion.template_id).where(
                TemplateVersion.status == VersionStatus.APPROVED.value
            )
        ).scalars()
    )
    return [t for t in _templates(db, entity) if t.id in approved]


def subtypes(db, entity: str) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for template in _templates(db, entity):
        if template.subtype:
            found.setdefault(template.agreement_type, set()).add(template.subtype)
    return {code: sorted(names) for code, names in found.items()}


def proposed(db, record: RequestRecord) -> dict:
    route = record.proposed_route or {}
    agreement_type = route.get("agreement_type") or record.request_type.agreement_type
    existing = executed_agreements.find(db, record.entity, record.existing_contract_id)
    if existing is not None and agreement_type == record.request_type.agreement_type:
        agreement_type = existing.agreement_type
    name = route.get("template")
    template = None
    subtype = None
    if name:
        matches = [t for t in _templates(db, record.entity) if t.name == name]
        if matches:
            subtype = matches[0].subtype or None
            published = {t.id for t in published_templates(db, record.entity)}
            template = next((t for t in matches if t.id in published), None)
    return {
        "agreement_type": agreement_type,
        "agreement_subtype": subtype,
        "template_id": str(template.id) if template else None,
        "template_name": name,
    }


def options(db, record: RequestRecord) -> dict:
    kinds = subtypes(db, record.entity)
    existing = (
        db.get(Contract, record.existing_contract_id) if record.existing_contract_id else None
    )
    return {
        "proposed": proposed(db, record),
        "agreement_types": [
            {"code": code, "label": label, "subtypes": kinds.get(code, [])}
            for code, label in agreements.AGREEMENT_TYPES.items()
        ],
        "templates": [
            {
                "id": t.id,
                "name": t.name,
                "agreement_type": t.agreement_type,
                "subtype": t.subtype,
            }
            for t in published_templates(db, record.entity)
        ],
        "needs_contract": record.request_type.code == CHANGE_EXISTING,
        "existing_contract": executed_agreements.brief(db, existing)
        if existing and existing.entity == record.entity
        else None,
        "reason_limit": REASON_LIMIT,
        **playbook_options(db, record),
    }


def _playbooks(db, entity: str) -> list[Playbook]:
    return list(
        db.execute(
            select(Playbook)
            .where(
                Playbook.retired_at.is_(None),
                Playbook.active.is_(True),
                (Playbook.entity == entity) | Playbook.entity.is_(None),
            )
            .order_by(Playbook.agreement_type, Playbook.subtype, Playbook.name)
        ).scalars()
    )


def proposed_playbook(db, entity: str, agreement_type: str | None, subtype: str | None):
    """The playbook for their paper: same agreement type, same sub-type where one exists."""
    fits = [p for p in _playbooks(db, entity) if p.agreement_type == agreement_type]
    return next((p for p in fits if subtype and p.subtype == subtype), fits[0] if fits else None)


def playbook_options(db, record: RequestRecord) -> dict:
    from app.services.counterparty_route import is_paper_request

    if not is_paper_request(record):
        return {"paper_review": False, "playbooks": [], "proposed_playbook_id": None}
    proposal = proposed(db, record)
    chosen = proposed_playbook(
        db, record.entity, proposal["agreement_type"], proposal["agreement_subtype"]
    )
    return {
        "paper_review": True,
        "playbooks": [
            {
                "id": p.id,
                "name": p.name,
                "agreement_type": p.agreement_type,
                "subtype": p.subtype,
                "version": p.version,
            }
            for p in _playbooks(db, record.entity)
        ],
        "proposed_playbook_id": chosen.id if chosen else None,
    }


def check_playbook_change(
    db, entity: str, agreement_type: str | None, proposed_id, chosen_id, reason: str | None
) -> tuple[Playbook | None, str | None, dict[str, str]]:
    """The playbook Legal chose, the reason, and every problem with them."""
    errors: dict[str, str] = {}
    reason = _text(reason)
    chosen = None
    if chosen_id:
        chosen = next((p for p in _playbooks(db, entity) if str(p.id) == str(chosen_id)), None)
        if chosen is None:
            errors["playbook_id"] = f"Choose a live playbook for {entity}."
        elif agreement_type and chosen.agreement_type != agreement_type:
            errors["playbook_id"] = "This playbook is for a different agreement type."
    if str(chosen_id or "") != str(proposed_id or ""):
        if not reason or len(reason) < PLAYBOOK_REASON_MIN:
            errors["playbook_change_reason"] = (
                f"State why the proposed playbook is changed, at least {PLAYBOOK_REASON_MIN} "
                "characters."
            )
    if reason and len(reason) > REASON_LIMIT:
        errors["playbook_change_reason"] = f"Keep the reason to {REASON_LIMIT} characters."
    return chosen, reason, errors


def _text(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


def confirm(db, record: RequestRecord, payload) -> tuple[dict, dict, dict, dict[str, str]]:
    """The proposal, the confirmed classification, the contract link, and every problem."""
    errors: dict[str, str] = {}
    proposal = proposed(db, record)
    given = payload.model_fields_set

    def chosen(field: str, default):
        return getattr(payload, field) if field in given else default

    agreement_type = payload.agreement_type or proposal["agreement_type"]
    if agreement_type not in agreements.AGREEMENT_TYPES:
        errors["agreement_type"] = "Choose an agreement type from the list."

    subtype = _text(chosen("agreement_subtype", proposal["agreement_subtype"]))
    if (
        subtype
        and "agreement_type" not in errors
        and subtype not in subtypes(db, record.entity).get(agreement_type, [])
    ):
        errors["agreement_subtype"] = "Choose a sub-type listed for this agreement type."

    template = None
    template_id = chosen("template_id", proposal["template_id"])
    if template_id:
        template = next(
            (t for t in published_templates(db, record.entity) if str(t.id) == str(template_id)),
            None,
        )
        if template is None:
            errors["template_id"] = f"Choose a published template for {record.entity}."
        elif template.agreement_type != agreement_type:
            errors["template_id"] = "This template is for a different agreement type."

    reason = _text(payload.classification_change_reason)
    if reason and len(reason) > REASON_LIMIT:
        errors["classification_change_reason"] = f"Keep the reason to {REASON_LIMIT} characters."

    link: dict = {"related_contract_id": None, "contract_unlisted_reason": None}
    if record.request_type.code == CHANGE_EXISTING:
        unlisted = _text(payload.contract_unlisted_reason)
        related = chosen("related_contract_id", record.existing_contract_id)
        if related:
            contract = executed_agreements.find(db, record.entity, related)
            if contract is None:
                errors["related_contract_id"] = (
                    f"Choose a signed {record.entity} agreement from the list."
                )
            else:
                link["related_contract_id"] = contract.id
        elif not unlisted:
            errors["related_contract_id"] = (
                "Link the signed agreement, or record why it is not on the platform."
            )
            errors["contract_unlisted_reason"] = "State why the agreement cannot be linked."
        elif len(unlisted) > REASON_LIMIT:
            errors["contract_unlisted_reason"] = f"Keep the reason to {REASON_LIMIT} characters."
        else:
            link["contract_unlisted_reason"] = unlisted

    confirmed = {
        "agreement_type": agreement_type,
        "agreement_subtype": subtype,
        "template_id": str(template.id) if template else None,
        "reason": reason,
    }
    return proposal, confirmed, link, errors


KEYS = ("agreement_type", "agreement_subtype", "template_id")


def changed(proposal: dict, confirmed: dict) -> bool:
    return any(proposal.get(key) != confirmed.get(key) for key in KEYS)

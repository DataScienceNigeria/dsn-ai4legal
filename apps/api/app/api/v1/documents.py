"""Document generation and review, M04 and M06."""

from __future__ import annotations

import logging
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, File, Response, UploadFile
from sqlalchemy import func, select, text

from app.api.v1 import document_review as review_routes
from app.api.v1.counterparties import registered_address
from app.core import access, assignment, audit, context, portal
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PlatformError,
    Refused,
    ValidationFailed,
)
from app.db.models.contract import Approval, SignatureRequest
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document, ReviewFinding
from app.db.models.intake import Attachment, Request, RequestType
from app.db.models.library import Clause, ClauseVersion, Template, TemplateVersion
from app.db.models.matter import Matter, MatterTransition
from app.db.models.organisation import Organisation
from app.db.models.platform import QualitySample
from app.domain.enums import (
    AUTHORITY_MATRIX,
    ApprovalDecision,
    AuthorityLevel,
    DocumentSide,
    DocumentType,
    MatterState,
    Role,
    VersionStatus,
)
from app.schemas.common import Ack
from app.schemas.matters import (
    AutoIssueRequest,
    DocumentOut,
    DriveLinkIn,
    DriveStatusOut,
    FindingDecision,
    FindingOut,
    GenerateRequest,
    IntegrityOut,
    LatestVersionOut,
    PartyDetailsConfirm,
    RoundSummary,
)
from app.services import (
    approval_invalidation,
    autoissue,
    counterparty_route,
    document_review,
    docx_comments,
    docx_import,
    docx_structure,
    drive,
    integrity,
    memory,
    merge_fields,
    notifications,
    party_details,
    requested_changes,
    storage,
    structure_checks,
    template_check,
)
from app.services.generation import (
    generate,
    generate_from_word,
    render_docx,
    validate_variables,
)
from app.services.hashing import file_hash

DOCUMENT_NOT_FOUND = "That document was not found."

logger = logging.getLogger(__name__)

DRIVE_CLOSED_SIGNED = "Signed copy. This is the final version; pulling from Drive is closed."
SOURCE_SAVE_CLOSED = (
    "Documents are not edited in the platform. Edit the draft in Google Drive and bring "
    "it in with Pull latest. For their paper, add the revised file to the matter."
)

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
GENERATED_FILE = "/generated/"

router = APIRouter(tags=["documents"])


def _clause_texts(db, references: list[str]) -> dict[str, dict]:
    """Only an approved, effective clause version may be merged."""
    today = date.today()
    out: dict[str, dict] = {}
    for version in db.execute(
        select(ClauseVersion)
        .join(Clause, Clause.id == ClauseVersion.clause_id)
        .where(ClauseVersion.reference.in_(references), Clause.retired_at.is_(None))
    ).scalars():
        if version.status != VersionStatus.APPROVED.value:
            continue
        if version.effective_date and version.effective_date > today:
            continue
        out[version.reference] = {
            "text": version.house_position,
            "provenance": "approved_clause",
        }
    return out


def _advance_on_generation(db, matter: Matter, principal) -> None:
    """Move an accepted matter into drafting when its first draft appears.

    Only that one step, and only where the state machine allows it. Anything
    later is a judgement about the work, and the platform does not make those:
    a matter in review moves on when the findings are cleared, not when a
    document happens to be regenerated.
    """
    if matter.status != MatterState.ACCEPTED.value:
        return

    matter.status = MatterState.DRAFTING.value
    matter.next_action = "Route the draft for approval"
    db.add(
        MatterTransition(
            matter_id=matter.id,
            from_state=MatterState.ACCEPTED.value,
            to_state=MatterState.DRAFTING.value,
            actor_id=uuid.UUID(principal.user_id),
            occurred_at=datetime.now(UTC),
            clock_running=True,
        )
    )
    audit.record(
        db,
        action="matter_transitioned",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        before_state={"status": MatterState.ACCEPTED.value},
        after_state={"status": MatterState.DRAFTING.value, "by": "document generated"},
    )


COUNTERPARTY_DISCLAIMER = (
    "Counterparty paper. Nothing in this document came from an approved clause, "
    "so it is never presented as house position and cannot be approved or signed "
    "from here."
)


PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"


def _served_as(data: bytes) -> tuple[str, str]:
    """The media type these bytes really are.

    A DOCX is a zip and a PDF says so in its first five bytes, which is enough
    to stop the two being confused. Anything else is served as a download
    rather than guessed at: a wrong type is worse than an unknown one, because
    the reader's browser acts on it.
    """
    if data.startswith(PDF_MAGIC):
        return "application/pdf", ".pdf"
    if data.startswith(ZIP_MAGIC):
        return DOCX_MEDIA_TYPE, ".docx"
    return "application/octet-stream", ""


def _store_counterparty_paper(
    db,
    principal,
    matter: Matter,
    *,
    filename: str,
    content_type: str,
    data: bytes,
    source: str,
    source_link: str | None = None,
) -> Document:
    """Turn their file into a document the review can walk.

    The split into blocks is the same deterministic heading and numbering split
    a template import uses, so what a reviewer reads on screen is what the
    comparison was given. Every block is marked ``counterparty``, which is what
    keeps it out of everything a generated document is eligible for.
    """
    try:
        blocks = docx_import.read_blocks(data)
    except docx_import.NotADocx as exc:
        # The comparison walks the paper clause by clause, so it needs the
        # document structure and not an image of it. A PDF is the usual case
        # here, and saying so is more use than repeating that it failed.
        hint = (
            "Counterparty paper has to be a Word file, because the review reads it "
            "clause by clause. Ask them for the .docx, or save the PDF as one."
            if filename.lower().endswith(".pdf")
            else str(exc)
        )
        raise ValidationFailed("That paper could not be read.", {"file": hint}) from exc

    if not blocks:
        raise ValidationFailed(
            "That paper could not be read.",
            {"file": "No clauses could be found in it, so there is nothing to compare."},
        )

    digest = file_hash(data)
    existing = (
        db.execute(
            select(Document).where(Document.matter_id == matter.id, Document.content_hash == digest)
        )
        .scalars()
        .first()
    )
    if existing is not None and existing.document_type != DocumentType.COUNTERPARTY.value:
        raise Conflict(
            f"That file is already on the matter as {counterparty_route.label(existing)}, "
            f"{existing.name}. It was not added again as counterparty paper."
        )
    if existing is not None:
        return existing

    key = storage.upload_key(matter.entity, f"matters/{matter.number}/counterparty", filename)
    storage.store.put(key, data, content_type)

    previous = list(db.execute(select(Document).where(Document.matter_id == matter.id)).scalars())

    document = Document(
        matter_id=matter.id,
        entity=matter.entity,
        name=filename,
        document_type=DocumentType.COUNTERPARTY.value,
        side=DocumentSide.COUNTERPARTY.value,
        version=len(previous) + 1,
        template_version_ref=None,
        clause_versions=[],
        input_values={},
        blocks=blocks,
        content_hash=digest,
        storage_key=key,
        classification=matter.classification,
        generated_by_id=uuid.UUID(principal.user_id),
        generated_at=datetime.now(UTC),
        novel_clause_count=0,
        open_items=[COUNTERPARTY_DISCLAIMER],
        consistency_checks=[],
    )
    from app.services.record_class import inherit_record_class

    inherit_record_class(document, matter)
    db.add(document)
    db.flush()
    if matter.next_action == counterparty_route.DRAFT_NEEDED:
        matter.next_action = counterparty_route.REVIEW_PAPER

    audit.record(
        db,
        action="counterparty_paper_added",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        related_type="document",
        related_id=str(document.id),
        after_state={
            "matter": matter.number,
            "filename": filename,
            "hash": digest,
            "clauses": len(blocks),
            "source": source,
            "source_link": source_link,
        },
    )
    return document


def _admit_paper(principal, matter: Matter, filename: str, content_type: str, data: bytes) -> None:
    storage.validate_upload(filename, content_type, data)
    clean, scan_detail = storage.scan_upload(data)
    if not clean:
        # On its own connection: the refusal below rolls this transaction
        # back, and a quarantined upload that leaves no trace is the one
        # upload anybody would want a record of.
        audit.record_refusal(
            action="upload_quarantined",
            object_type="matter",
            object_id=matter.number,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter.entity,
            detail=scan_detail,
        )
        raise ValidationFailed(
            "This file was refused and has been quarantined.", {"file": scan_detail}
        )


@router.post("/matters/{matter_id}/paper", status_code=201, dependencies=[Assigned])
def add_counterparty_paper(
    matter_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    """Upload their draft so it can be measured against the playbook.

    Scanned before it is stored, like every other upload. A file that fails the
    scan is quarantined and the refusal is recorded, because a document that
    arrived from outside is exactly where a hostile payload would be.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")

    data = file.file.read()
    content_type = file.content_type or DOCX_MEDIA_TYPE
    _admit_paper(principal, matter, file.filename or "", content_type, data)

    document = _store_counterparty_paper(
        db,
        principal,
        matter,
        filename=file.filename or "counterparty-paper.docx",
        content_type=content_type,
        data=data,
        source="upload",
    )
    return _to_out(document)


@router.post("/matters/{matter_id}/paper/from-drive", status_code=201, dependencies=[Assigned])
def add_counterparty_paper_from_drive(
    matter_id: uuid.UUID, payload: DriveLinkIn, db: Db, principal: CurrentUser
) -> DocumentOut:
    """Fetch their draft from a Google Docs or Drive link and add it as counterparty paper.

    The file must be in a Shared Drive the platform's service account belongs
    to. It is read once, as it stands now, and goes through the same checks and
    malware scan as an upload. A Google Doc is exported as Word.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")

    file_id = drive.file_id_from_link(payload.url)
    fetched = drive.fetch(file_id, session=db, entity=matter.entity)
    name = (fetched.meta.name or "counterparty-paper").strip()
    if not name.lower().endswith(".docx"):
        name = f"{name}.docx"
    _admit_paper(principal, matter, name, DOCX_MEDIA_TYPE, fetched.data)

    document = _store_counterparty_paper(
        db,
        principal,
        matter,
        filename=name,
        content_type=DOCX_MEDIA_TYPE,
        data=fetched.data,
        source="google_drive",
        source_link=payload.url.strip(),
    )
    return _to_out(document)


@router.post(
    "/matters/{matter_id}/paper/from-attachment/{attachment_id}",
    status_code=201,
    dependencies=[Assigned],
)
def adopt_attachment_as_paper(
    matter_id: uuid.UUID, attachment_id: uuid.UUID, db: Db, principal: CurrentUser
) -> DocumentOut:
    """Take paper that arrived with the request and make it reviewable.

    Most counterparty drafts arrive attached to the request rather than by
    email afterwards, and an attachment is stored evidence rather than a
    document the review can walk. This copies it across without re-uploading,
    so the reviewer is looking at the bytes the requester actually sent. The
    attachment stays where it is: it is the record of what arrived.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")

    attachment = db.get(Attachment, attachment_id)
    if attachment is None or attachment.request_id != matter.request_id:
        raise NotFound("That attachment is not on the request this matter came from.")

    if attachment.scan_status != "clean":
        raise Refused(
            "That attachment cannot be used as paper.",
            [f"It is recorded as {attachment.scan_status} rather than clean."],
        )

    try:
        data = storage.store.get(attachment.storage_key)
    except Exception as exc:
        # Broad on purpose. The object store raises its own error type and the
        # local fallback raises OSError, and either way the answer to the
        # caller is the same: the row says there is a file and there is not.
        raise NotFound("The stored file behind that attachment could not be read.") from exc

    document = _store_counterparty_paper(
        db,
        principal,
        matter,
        filename=attachment.filename,
        content_type=attachment.content_type,
        data=data,
        source=f"attachment {attachment.id}",
    )
    return _to_out(document)


def _record_values(db, matter: Matter, organisation, counterparty) -> tuple[dict, dict]:
    request = db.get(Request, matter.request_id) if matter.request_id else None
    return merge_fields.collect(
        matter=matter,
        organisation=organisation,
        counterparty=counterparty,
        answers=request.answers if request else None,
        today=date.today(),
        address_of=registered_address,
    )


@router.get("/matters/{matter_id}/template-values")
def template_values(
    matter_id: uuid.UUID, template_reference: str, db: Db, principal: CurrentUser
) -> list[dict]:
    """Each field the template declares, with the value the records give it.

    The generate form asks only for what is left, and shows where every other
    value comes from so Legal can overwrite one that is wrong.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    if not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    version = review_routes.template_for(db, matter, template_reference)
    from app.services.record_class import guard_usable_on_matter

    _template = db.get(Template, version.template_id)
    guard_usable_on_matter(
        matter,
        _template,
        field="template_reference",
        name=_template.name if _template else template_reference,
    )
    organisation = db.execute(
        select(Organisation).where(Organisation.entity_code == matter.entity)
    ).scalar_one_or_none()
    counterparty = db.get(Counterparty, matter.counterparty_id) if matter.counterparty_id else None
    values, sources = _record_values(db, matter, organisation, counterparty)
    merge_fields.apply(values, sources, {})
    return [
        {
            **item,
            "value": None if values.get(item["name"]) is None else str(values[item["name"]]),
            "filled_from": sources.get(item["name"]),
        }
        for item in version.variables or []
    ]


@router.post("/documents/generate", status_code=201)
def generate_document(payload: GenerateRequest, db: Db, principal: CurrentUser) -> DocumentOut:
    """Deterministic assembly from an approved template version.

    Nothing generative happens here, which is what makes tier 1 auto-issue
    defensible.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, payload.matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    assignment.ensure_assigned(db, principal, matter.id)
    if counterparty_route.draft_needed(db, matter):
        raise Refused(
            "Counterparty draft needed.",
            [
                "This request said the counterparty's draft would be used. Add their draft "
                "as counterparty paper first; drafting and review wait until it is on the matter."
            ],
        )

    version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == payload.template_reference)
    ).scalar_one_or_none()
    if version is None:
        raise NotFound("That template version was not found.")

    refusals: list[str] = []
    if version.status == VersionStatus.SUSPENDED.value:
        pass
    elif version.status != VersionStatus.APPROVED.value:
        refusals.append(
            f"{version.reference} is {version.status}. Only an approved version may generate."
        )
    if version.effective_date and version.effective_date > date.today():
        refusals.append(f"{version.reference} does not take effect until {version.effective_date}.")

    template = db.get(Template, version.template_id)
    from app.services.record_class import guard_usable_on_matter

    guard_usable_on_matter(
        matter,
        template,
        field="template_reference",
        name=template.name if template else version.reference,
    )
    if version.status == VersionStatus.SUSPENDED.value:
        refusals.append(
            f"{template.name if template else version.reference} is suspended: "
            f"{version.suspension_reason or 'no reason recorded.'}"
        )
    if template and template.retired_at is not None:
        refusals.append(f"{template.code} is retired and can no longer generate.")
    retired_clauses = sorted(
        {
            clause.category
            for clause in db.execute(
                select(Clause)
                .join(ClauseVersion, ClauseVersion.clause_id == Clause.id)
                .where(
                    ClauseVersion.reference.in_(version.clause_references or []),
                    Clause.retired_at.is_not(None),
                )
            ).scalars()
        }
    )
    if retired_clauses:
        refusals.append(
            f"The template uses retired clauses: {', '.join(retired_clauses)}. "
            "Update the template or restore them."
        )
    if template and matter.entity not in (template.entity_applicability or []):
        refusals.append(f"{template.code} does not apply to {matter.entity}.")

    counterparty = db.get(Counterparty, matter.counterparty_id) if matter.counterparty_id else None
    if counterparty is None:
        party_details.require_linked_counterparty(matter)
        refusals.append("The counterparty record on this matter is incomplete.")

    organisation = db.execute(
        select(Organisation).where(Organisation.entity_code == matter.entity)
    ).scalar_one_or_none()

    base, base_sources = review_routes.base_facts(matter, organisation, counterparty)
    facts = {**base, **payload.facts}

    merged, sources = _record_values(db, matter, organisation, counterparty)
    merge_fields.apply(merged, sources, payload.facts)
    facts.update(merged)

    # Every blocker in one answer. Raising at the first group meant a matter
    # with no counterparty never said which template facts were also missing,
    # so it was fixed one refusal at a time.
    _, missing, _ = validate_variables(
        [
            declaration
            for declaration in version.variables or []
            if counterparty or not declaration["name"].startswith("counterparty")
        ],
        facts,
    )
    refusals.extend(missing)
    dpia = document_review.dpia_block(db, matter)
    if dpia:
        refusals.append(dpia)
    if refusals:
        raise Refused("This document cannot be generated.", refusals)
    document_review.refuse_generation(
        review_routes.generation_state(db, matter, version, payload.facts)
    )

    expected_parties = [facts["our_entity"], counterparty.legal_name]
    if version.source_key:
        try:
            source = storage.store.get(version.source_key)
        except storage.DocumentMissing as exc:
            raise Refused(
                "This document cannot be generated.",
                [
                    f"The Word file of {version.reference} is missing from the document "
                    "store, so the template's own formatting and numbering cannot be used. "
                    "Upload the template file again."
                ],
            ) from exc
        result = generate_from_word(
            template_reference=version.reference,
            source=source,
            declared_variables=version.variables or [],
            facts=facts,
            expected_parties=expected_parties,
        )
    else:
        result = generate(
            template_reference=version.reference,
            body=version.body,
            declared_variables=version.variables,
            facts=facts,
            clause_texts=_clause_texts(db, version.clause_references or []),
            expected_parties=expected_parties,
        )

    # Generation is deterministic, so two callers asking for the same document
    # produce the same hash. Without this lock both pass the check below and
    # both insert, which a load test at eight concurrent callers reproduced
    # every time. The lock is transaction-scoped and released on commit.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"generate:{matter.id}:{result.content_hash}"},
    )

    existing = (
        db.execute(
            select(Document)
            .where(Document.matter_id == matter.id, Document.content_hash == result.content_hash)
            .order_by(Document.created_at)
        )
        .scalars()
        .first()
    )
    if existing is not None:
        if existing.party_details_changed:
            party_details.clear_flag(existing, "regenerated", principal.name, None)
        return _to_out(existing)

    previous = list(db.execute(select(Document).where(Document.matter_id == matter.id)).scalars())

    document = Document(
        matter_id=matter.id,
        entity=matter.entity,
        name=payload.name or f"{template.name if template else version.reference}, {matter.number}",
        document_type=DocumentType.DRAFT.value,
        version=len(previous) + 1,
        template_version_ref=version.reference,
        clause_versions=result.clause_references,
        input_values=result.values,
        input_sources={
            name: sources.get(name)
            or ("legal" if name in payload.facts else base_sources.get(name, "legal"))
            for name, value in result.values.items()
            if value not in (None, "")
        },
        blocks=[
            {
                "key": b.key,
                "number": b.number,
                "heading": b.heading,
                "text": b.text,
                "provenance": b.provenance,
                "source_reference": b.source_reference,
                "novel": b.novel,
                "role": b.role,
            }
            for b in result.blocks
        ],
        content_hash=result.content_hash,
        classification=matter.classification,
        generated_by_id=uuid.UUID(principal.user_id),
        generated_at=datetime.now(UTC),
        novel_clause_count=result.novel_count,
        open_items=result.open_items,
        consistency_checks=[c.as_dict() for c in result.checks],
    )
    from app.services.record_class import inherit_record_class

    inherit_record_class(document, matter)
    if result.file is not None:
        document.storage_key = (
            f"matters/{matter.number}{GENERATED_FILE}{version.reference}-"
            f"{result.content_hash[:12]}.docx"
        )
        storage.store.put(document.storage_key, result.file, DOCX_MEDIA_TYPE)
    db.add(document)
    db.flush()

    # The matter moves itself. A matter sat at "accepted" while somebody
    # assembled a document from an approved template, which is the definition
    # of drafting, and left the person to remember to say so afterwards. A
    # state nobody updates is a state nobody trusts, and the delivery dashboard
    # reads these.
    _advance_on_generation(db, matter, principal)
    party_details.clear_superseded(db, matter.id, document.id, principal.name)

    if previous:
        latest = max(previous, key=lambda d: d.version)
        approval_invalidation.on_new_version(
            db,
            matter,
            latest,
            document,
            principal,
            trigger="regenerated",
            reason=f"Version {document.version} was generated by {principal.name}.",
        )

    db.flush()
    review_routes.run_document_review(db, document, principal)
    audit.record(
        db,
        action="document_generated",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        related_type="document",
        related_id=str(document.id),
        after_state={
            "hash": document.content_hash,
            "template": version.reference,
            "clauses": result.clause_references,
            "generated_from": "word_source" if result.file is not None else "saved_text",
            "source_hash": version.source_hash if result.file is not None else None,
            "file": document.storage_key,
            "validation": "passed"
            if all(c.passed or not c.blocking for c in result.checks)
            else "blocked",
        },
    )
    return _to_out(document)


def _expected_parties(db, document: Document) -> list[str]:
    matter = db.get(Matter, document.matter_id) if document.matter_id else None
    counterparty = (
        db.get(Counterparty, matter.counterparty_id) if matter and matter.counterparty_id else None
    )
    organisation = (
        db.execute(
            select(Organisation).where(Organisation.entity_code == document.entity)
        ).scalar_one_or_none()
        if document.entity
        else None
    )
    return [
        name
        for name in (
            organisation.legal_name if organisation else None,
            counterparty.legal_name if counterparty else None,
        )
        if name
    ]


def _file_checks(data: bytes, expected: list[str] | None, ours: bool) -> list:
    """Numbering, references and the rest, read from the Word file itself."""
    structure = docx_structure.read(data)
    items, schedules = structure_checks.items_from_structure(structure)
    checks = structure_checks.run_document(items, schedules, expected or None)
    if ours:
        checks.append(template_check.output_check(data))
    return checks


def _check_rows(checks: list) -> tuple[list[dict], list[str]]:
    return [check.as_dict() for check in checks], [
        f"{check.name.replace('_', ' ')}: {item}"
        for check in checks
        if not check.passed
        for item in check.items
    ]


def _to_out(document: Document) -> DocumentOut:
    model = DocumentOut.model_validate(document)
    model.signed_copy_held = (
        bool(document.storage_key)
        and document.immutable
        and GENERATED_FILE not in document.storage_key
    )
    return model


@router.get("/documents/{document_id}")
def get_document(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> DocumentOut:
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    return _with_drive_state(db, document, principal)


@router.post("/documents/{document_id}/party-details-confirm", dependencies=[Assigned])
def confirm_party_details(
    document_id: uuid.UUID, payload: PartyDetailsConfirm, db: Db, principal: CurrentUser
) -> DocumentOut:
    """Legal records that the draft still names the party correctly after a
    register change, so it may go forward without regeneration."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    if not document.party_details_changed:
        raise Conflict("This draft has no party details change waiting for a decision.")
    flagged = document.party_details_changed
    cleared = party_details.clear_flag(
        document, "confirmed", principal.name, (payload.reason or "").strip() or None
    )
    audit.record(
        db,
        action="party_details_confirmed",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        before_state=flagged,
        after_state=cleared,
    )
    db.flush()
    return _with_drive_state(db, document, principal)


@router.get("/documents/{document_id}/signed")
def signed_copy(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    """The executed copy as it was signed, with the signatures on it.

    Not the same thing as the download. That renders from the stored blocks,
    which are the wording, and the wording is what it was before anybody
    signed: the signatures exist only on the file the signing service stamped.
    This serves the file itself, out of the immutable store.
    """
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    if not document.storage_key or GENERATED_FILE in document.storage_key:
        raise NotFound(
            "No signed copy is held for this document. It may not have been executed "
            "through the signing service."
        )

    try:
        data = storage.store.get(document.storage_key)
    except Exception as exc:
        raise NotFound("The signed copy could not be read from the archive.") from exc

    audit.record(
        db,
        action="signed_copy_read",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
    )
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{document.name}, signed.pdf"',
            "X-Content-Hash": document.content_hash,
        },
    )


@router.get("/documents/{document_id}/hash")
def get_hash(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    return {
        "document_id": str(document.id),
        "content_hash": document.content_hash if context.sees_hashes() else None,
        "template_version": document.template_version_ref,
        "clause_versions": document.clause_versions,
        "immutable": document.immutable,
    }


@router.get("/documents/{document_id}/integrity", response_model=IntegrityOut)
def document_integrity(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> IntegrityOut:
    """Whether the stored document is still exactly what the record says, checked on the server."""
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    result = integrity.check(document)
    if result.status == integrity.CHANGED:
        audit.record(
            db,
            action="document_integrity_failed",
            object_type="document",
            object_id=str(document.id),
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=document.entity,
            matter_id=document.matter_id,
            principal=principal,
            after_state={"basis": result.basis, "version": document.version},
        )
        db.flush()
    return IntegrityOut(
        status=result.status,
        basis=result.basis,
        detail=result.detail,
        checked_at=result.checked_at,
    )


def _document_bytes(document: Document) -> bytes:
    # Their file, where we hold it.
    #
    # Rebuilding a counterparty draft from the blocks we split it into returns
    # a document that says the same words in none of the same ways: their
    # numbering, their defined terms, their formatting, all replaced by ours.
    # It is also what the reviewer edits and what goes back to them, so it has
    # to be the file they sent, not our reading of it.
    data: bytes | None = None
    if document.storage_key:
        try:
            data = storage.store.get(document.storage_key)
        except Exception:
            # The record outlives the object store in development, and a
            # missing file is a reason to fall back to the blocks rather than
            # to refuse the reader their document.
            data = None

    if data is None:
        from app.services.generation import GeneratedBlock, GenerationResult

        result = GenerationResult(
            blocks=[
                GeneratedBlock(
                    key=b["key"],
                    number=b["number"],
                    heading=b["heading"],
                    text=b["text"],
                    provenance=b.get("provenance", "template_text"),
                    source_reference=b.get("source_reference"),
                )
                for b in document.blocks
            ],
            values=document.input_values,
            checks=[],
            content_hash=document.content_hash,
            template_reference=document.template_version_ref or "",
            clause_references=document.clause_versions,
        )
        data = render_docx(result, document.name)
    return data


@router.get("/documents/{document_id}/download")
def download(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    portal.ensure_waiting_document(db, principal, document.id, DOCUMENT_NOT_FOUND)

    data = _document_bytes(document)

    audit.record(
        db,
        action="document_downloaded",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
    )
    # What it actually is, not what we would like it to be. A signed copy is
    # commonly a PDF and their paper is sometimes one; both were served under
    # the DOCX type, so the editor was handed a file it could not unzip and
    # failed with a message about a source it could not prepare. The sniff is
    # on the bytes rather than the filename because the object store holds
    # whatever was uploaded.
    media_type, extension = _served_as(data)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{document.name}{extension}"',
            **({} if portal.portal_only(principal) else {"X-Content-Hash": document.content_hash}),
        },
    )


@router.get("/matters/{matter_id}/documents")
def list_documents(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[DocumentOut]:
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    documents = db.execute(
        select(Document).where(Document.matter_id == matter_id).order_by(Document.version.desc())
    ).scalars()
    return [_to_out(d) for d in documents]


@router.put("/documents/{document_id}/source", dependencies=[Assigned])
def save_document_source(document_id: uuid.UUID, principal: CurrentUser) -> None:
    """Refused. Edits are made in Google Drive and brought in with a pull."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    raise Conflict(SOURCE_SAVE_CLOSED)


OUR_AGREEMENT = (
    DocumentType.DRAFT.value,
    DocumentType.EXECUTED.value,
    DocumentType.DSN_REVISION.value,
)


def _later_version(db, document: Document) -> Document | None:
    if document.matter_id is None:
        return None
    return (
        db.execute(
            select(Document)
            .where(
                Document.matter_id == document.matter_id,
                Document.version > document.version,
                Document.document_type.in_(OUR_AGREEMENT),
            )
            .order_by(Document.version.desc())
        )
        .scalars()
        .first()
    )


def drive_closed_reason(db, document: Document) -> str | None:
    """Why this copy no longer takes a pull from Drive, or None while it does."""
    if document.immutable or document.document_type == DocumentType.EXECUTED.value:
        return DRIVE_CLOSED_SIGNED
    later = _later_version(db, document)
    if later is not None:
        return (
            f"Superseded by version {later.version}. Pulling from Drive is closed on this "
            "copy; use the latest version instead."
        )
    return None


def _editable_agreement(db, document_id: uuid.UUID, principal) -> Document:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    closed = drive_closed_reason(db, document)
    if closed:
        raise Conflict(closed)
    if document.document_type not in (DocumentType.DRAFT.value, DocumentType.DSN_REVISION.value):
        raise Conflict(
            "Only a generated draft is reviewed in Google Drive. Counterparty paper is not."
        )
    if document.matter_id is None:
        raise Conflict("Only a draft on a matter is reviewed in Google Drive.")
    document_review.refuse_unaccepted_ai_draft(document, "use Google Drive")
    return document


@contextmanager
def _drive_failure_reference(document: Document, act: str) -> Iterator[None]:
    """Log a failed Drive call under a short reference the person can quote."""
    try:
        yield
    except PlatformError as exc:
        reference = secrets.token_hex(4).upper()
        logger.warning(
            "Drive %s failed for document %s, reference %s: %s %s",
            act,
            document.id,
            reference,
            exc.detail,
            exc.field_errors or "",
            exc_info=exc.__cause__ is not None,
        )
        exc.detail = f"{exc.detail} Nothing was changed. Reference: {reference}"
        raise
    except Exception as exc:
        reference = secrets.token_hex(4).upper()
        logger.exception(
            "Drive %s failed for document %s, reference %s", act, document.id, reference
        )
        raise drive.DriveUnavailable(
            f"The {act} from Google Drive failed. Nothing was changed. Reference: {reference}"
        ) from exc


def _drive_modified_at(meta: drive.DriveMeta) -> datetime | None:
    if not meta.modified_at:
        return None
    return datetime.fromisoformat(meta.modified_at.replace("Z", "+00:00"))


def _drive_state(document: Document, meta: drive.DriveMeta, trigger: str) -> dict:
    return {
        "trigger": trigger,
        "drive_file_id": document.drive_file_id,
        "drive_version": meta.version or None,
        "drive_modified_at": meta.modified_at or None,
        "drive_modified_by": meta.modified_by_email or meta.modified_by_name or None,
    }


@router.put(
    "/documents/{document_id}/drive-link",
    response_model=DocumentOut,
    dependencies=[Assigned],
)
def save_drive_link(
    document_id: uuid.UUID, payload: DriveLinkIn, db: Db, principal: CurrentUser
) -> DocumentOut:
    """Record where in Google Drive the team is reviewing this draft."""
    document = _editable_agreement(db, document_id, principal)
    file_id = drive.file_id_from_link(payload.url)
    url = payload.url.strip()
    if url == document.drive_url:
        return _to_out(document)
    before = document.drive_url
    document.drive_url = url
    document.drive_file_id = file_id
    audit.record(
        db,
        action="document_drive_link_saved",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        before_state={"drive_url": before},
        after_state={"drive_url": url},
    )
    db.flush()
    return _to_out(document)


def pull_latest(db, document: Document, principal, trigger: str) -> Document:
    """Freeze the Drive file as it stands now and return the copy that holds it.

    The same document comes back when Drive has nothing newer, so a pull or a
    submission with no Drive change never makes a version. The new version holds
    the file itself, so what is approved and signed is exactly what was pulled,
    whatever happens to the Drive file afterwards.
    """
    if not document.drive_file_id:
        raise ValidationFailed(
            "Save the Drive link before pulling.", {"url": "A Drive link is required."}
        )

    with _drive_failure_reference(document, "pull"):
        meta = drive.metadata(document.drive_file_id, session=db, entity=document.entity)
        same_revision = bool(meta.version) and meta.version == document.drive_version
        if same_revision or (document.drive_version and drive.changed_by_platform(meta)):
            _record_unchanged_pull(db, document, principal, meta, trigger)
            return document
        pulled = drive.download(
            document.drive_file_id, meta, session=db, entity=document.entity
        )
        digest = storage.validate_upload(document.name, DOCX_MEDIA_TYPE, pulled.data)
        if digest == document.content_hash:
            _record_unchanged_pull(db, document, principal, meta, trigger)
            return document
        clean, scan_detail = storage.scan_upload(pulled.data)
        if not clean:
            raise ValidationFailed(
                "The file from Drive failed the malware scan.", {"file": scan_detail}
            )
        try:
            blocks = docx_import.read_blocks(pulled.data)
        except docx_import.NotADocx as exc:
            raise ValidationFailed(
                "The file from Drive could not be read.", {"file": str(exc)}
            ) from exc
        if not blocks:
            raise ValidationFailed(
                "The file from Drive could not be read.", {"file": "It has no text in it."}
            )
        for block in blocks:
            block["provenance"] = "drive_edit"
        checks, open_items = _check_rows(
            _file_checks(pulled.data, _expected_parties(db, document), ours=True)
        )

        matter = db.get(Matter, document.matter_id)
        if matter is None:
            raise NotFound("That matter was not found.")
        held = db.execute(
            select(Document.version).where(
                Document.matter_id == matter.id, Document.content_hash == digest
            )
        ).scalar_one_or_none()
        if held is not None:
            raise Conflict(
                f"The Drive file is identical to version {held} already on this matter, "
                "so there is nothing new to pull."
            )
        previous = db.execute(select(Document.id).where(Document.matter_id == matter.id)).all()
        key = storage.upload_key(
            matter.entity, f"matters/{matter.number}/drive", f"{document.name}.docx"
        )
        storage.store.put(key, pulled.data, DOCX_MEDIA_TYPE)

    version = Document(
        matter_id=document.matter_id,
        contract_id=document.contract_id,
        entity=document.entity,
        name=document.name,
        document_type=(
            DocumentType.DSN_REVISION.value
            if document.document_type == DocumentType.DSN_REVISION.value
            else DocumentType.DRAFT.value
        ),
        revises_document_id=document.revises_document_id,
        version=len(previous) + 1,
        template_version_ref=document.template_version_ref,
        clause_versions=list(document.clause_versions),
        input_values=dict(document.input_values),
        input_sources=document.input_sources,
        blocks=blocks,
        content_hash=digest,
        storage_key=key,
        classification=document.classification,
        generated_by_id=uuid.UUID(principal.user_id),
        generated_at=datetime.now(UTC),
        novel_clause_count=0,
        open_items=open_items,
        consistency_checks=checks,
        supersedes_id=document.id,
        drive_url=document.drive_url,
        drive_file_id=document.drive_file_id,
        drive_version=meta.version or None,
        drive_modified_at=_drive_modified_at(meta),
        drive_modified_by_name=meta.modified_by_name or None,
        drive_modified_by_email=meta.modified_by_email or None,
        party_details_changed=document.party_details_changed,
    )
    db.add(version)
    db.flush()
    change = approval_invalidation.on_new_version(
        db,
        matter,
        document,
        version,
        principal,
        trigger="drive_pull",
        reason=f"Version {version.version} pulled from Drive by {principal.name}.",
    )

    audit.record(
        db,
        action="document_pulled_from_drive",
        object_type="document",
        object_id=str(version.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        matter_id=document.matter_id,
        principal=principal,
        related_type="document",
        related_id=str(version.id),
        after_state={
            "from": str(document.id),
            "from_version": document.version,
            "from_hash": document.content_hash,
            "version": version.version,
            "hash": digest,
            "approvals_invalidated": change.approvals_invalidated if change else 0,
            **_drive_state(document, meta, trigger),
        },
    )
    db.flush()
    return version


def _record_unchanged_pull(db, document: Document, principal, meta: drive.DriveMeta, trigger: str):
    document.drive_version = meta.version or document.drive_version
    document.drive_modified_at = _drive_modified_at(meta) or document.drive_modified_at
    document.drive_modified_by_name = meta.modified_by_name or document.drive_modified_by_name
    document.drive_modified_by_email = meta.modified_by_email or document.drive_modified_by_email
    audit.record(
        db,
        action="document_drive_unchanged",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        after_state={"version": document.version, **_drive_state(document, meta, trigger)},
    )
    db.flush()


def _latest_version(db, document: Document, principal) -> LatestVersionOut | None:
    """The newest version of our agreement on the matter that the caller may open."""
    if portal.portal_only(principal) or document.document_type not in OUR_AGREEMENT:
        return None
    latest = _later_version(db, document) or document
    if latest is not document:
        try:
            access.ensure_document(db, principal, latest, DOCUMENT_NOT_FOUND)
        except NotFound:
            latest = document
    return LatestVersionOut(
        id=latest.id,
        name=latest.name,
        version=latest.version,
        signed=latest.immutable or latest.document_type == DocumentType.EXECUTED.value,
        ai_proposed=latest.ai_proposed,
        drive_url=latest.drive_url,
    )


def _with_drive_state(db, document: Document, principal) -> DocumentOut:
    model = _to_out(document)
    model.drive_closed = drive_closed_reason(db, document)
    model.latest = _latest_version(db, document, principal)
    return model


@router.post(
    "/documents/{document_id}/drive-pull",
    response_model=DocumentOut,
    dependencies=[Assigned],
)
def pull_from_drive(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> DocumentOut:
    """Fetch the Drive file as it stands now and save it as the next version."""
    document = _editable_agreement(db, document_id, principal)
    return _with_drive_state(db, pull_latest(db, document, principal, "pull"), principal)


@router.post(
    "/documents/{document_id}/drive-push",
    response_model=DocumentOut,
    dependencies=[Assigned],
)
def push_to_drive(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> DocumentOut:
    """Upload this draft to the matter's folder in the legal Shared Drive as a Google Doc."""
    document = _editable_agreement(db, document_id, principal)
    matter = db.get(Matter, document.matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    # One push at a time per matter, so two clicks never make two folders or
    # two copies of the same version.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"drive-push:{matter.id}"},
    )
    db.refresh(document)
    if document.drive_file_id:
        raise Conflict("This version is already in Google Drive. Open it from the link.")

    with _drive_failure_reference(document, "upload"):
        folder = drive.matter_folder(matter.number)
        uploaded = drive.upload_google_doc(
            folder,
            f"{document.name} (version {document.version})",
            _document_bytes(document),
            session=db,
            entity=document.entity,
        )

    document.drive_url = uploaded.url
    document.drive_file_id = uploaded.file_id
    document.drive_version = uploaded.meta.version or None
    document.drive_modified_at = _drive_modified_at(uploaded.meta)
    document.drive_modified_by_name = uploaded.meta.modified_by_name or None
    document.drive_modified_by_email = uploaded.meta.modified_by_email or None
    audit.record(
        db,
        action="document_pushed_to_drive",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        matter_id=matter.id,
        principal=principal,
        after_state={
            "version": document.version,
            "hash": document.content_hash,
            "folder": matter.number,
            **_drive_state(document, uploaded.meta, "push"),
        },
    )
    db.flush()
    return _with_drive_state(db, document, principal)


def _revision_number(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


@router.get("/documents/{document_id}/drive-status", response_model=DriveStatusOut)
def drive_status(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> DriveStatusOut:
    """The Drive file's revision and last change, read without downloading it."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    if not document.drive_file_id:
        raise NotFound("This document has no Drive link.")
    with _drive_failure_reference(document, "status check"):
        meta = drive.metadata(document.drive_file_id, session=db, entity=document.entity)
    in_drive = _revision_number(meta.version)
    frozen = _revision_number(document.drive_version)
    if in_drive is not None and frozen is not None:
        newer = in_drive > frozen
    else:
        newer = bool(meta.version) and meta.version != document.drive_version
    if newer and document.drive_version and drive.changed_by_platform(meta):
        newer = False
    return DriveStatusOut(
        drive_version=meta.version or None,
        frozen_version=document.drive_version,
        modified_at=_drive_modified_at(meta),
        modified_by_name=meta.modified_by_name or None,
        modified_by_email=meta.modified_by_email or None,
        trashed=meta.trashed,
        newer_in_drive=newer,
    )


def _comment_body(finding: ReviewFinding) -> str:
    """One finding as it reads in the margin of their document."""
    proposed = finding.edited_text or finding.suggested_redline or "not recorded"
    return (
        f"{finding.severity.upper()}. {finding.title}\n\n"
        f"Our position: {finding.house_position or 'not recorded'}\n\n"
        f"Proposed: {proposed}"
    )


@router.get("/matters/{matter_id}/findings/export")
def export_findings(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    """Their paper back, with this round's findings as comments in the margin.

    Half of every negotiation happens where this platform cannot see. Their
    counsel works in Word, ours in a shared document, and the version that
    comes back was argued over in a meeting nobody minuted. The answer is not
    to insist the work happens here: it is to send the findings out in the
    format all of those tools already read, and to re-read the returned file to
    find out what was settled.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")

    latest = db.execute(
        select(func.max(ReviewFinding.round)).where(ReviewFinding.matter_id == matter_id)
    ).scalar()
    findings = list(
        db.execute(
            select(ReviewFinding)
            .where(ReviewFinding.matter_id == matter_id, ReviewFinding.round == latest)
            .order_by(ReviewFinding.sequence)
        ).scalars()
    )
    if not findings:
        raise Conflict("This matter has no findings to export.")

    document = db.get(Document, findings[0].document_id) if findings[0].document_id else None
    if document is None or not document.storage_key:
        raise Conflict(
            "The paper these findings were raised against is not held here, so there is "
            "nothing to write them onto."
        )

    try:
        source = storage.store.get(document.storage_key)
    except Exception as exc:
        raise Conflict("Their paper could not be read from the archive.") from exc

    initials = "".join(word[0] for word in principal.name.split()[:2]).upper() or "LG"
    annotated = docx_comments.annotate(
        source,
        [
            docx_comments.Note(
                anchor=finding.their_text or "",
                author=principal.name,
                initials=initials,
                body=_comment_body(finding),
            )
            for finding in findings
            # An absent clause has no text in their draft to comment against.
            # It is named in the covering note instead of being anchored to a
            # paragraph that has nothing to do with it.
            if not finding.clause_absent and finding.their_text
        ],
    )

    audit.record(
        db,
        action="findings_exported",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={
            "round": latest,
            "document": document.name,
            "placed": len(annotated.placed),
            "unplaced": len(annotated.unplaced),
        },
    )

    name = f"{matter.number}-round-{latest}-{document.name}"
    return Response(
        content=annotated.data,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Findings-Placed": str(len(annotated.placed)),
            "X-Findings-Unplaced": str(len(annotated.unplaced)),
        },
    )


@router.get("/matters/{matter_id}/findings", response_model=list[FindingOut])
def list_findings(
    matter_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    round: int | None = None,
) -> list[ReviewFinding]:
    """Findings on this matter, the latest round unless one is named.

    A matter under negotiation carries every round it has been through. Showing
    all of them at once reads as a growing pile of complaints rather than as an
    argument that is being settled, so the default is the round in hand.
    """
    stmt = select(ReviewFinding).where(ReviewFinding.matter_id == matter_id)
    if round is None:
        latest = db.execute(
            select(func.max(ReviewFinding.round)).where(ReviewFinding.matter_id == matter_id)
        ).scalar()
        if latest:
            stmt = stmt.where(ReviewFinding.round == latest)
    else:
        stmt = stmt.where(ReviewFinding.round == round)

    return list(db.execute(stmt.order_by(ReviewFinding.sequence)).scalars())


@router.get("/matters/{matter_id}/review-rounds", response_model=list[RoundSummary])
def list_rounds(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[RoundSummary]:
    """Every pass over their paper, and what each one changed.

    Settled counts the points the previous round raised that this one's paper
    no longer carries. Newly raised counts the points that appear here for the
    first time, which on a second or third round is what the counterparty
    altered while the argument was about something else.
    """
    findings = list(
        db.execute(
            select(ReviewFinding)
            .where(ReviewFinding.matter_id == matter_id)
            .order_by(ReviewFinding.round, ReviewFinding.sequence)
        ).scalars()
    )
    if not findings:
        return []

    names: dict[uuid.UUID, str] = {}
    summaries: list[RoundSummary] = []
    for number in sorted({finding.round for finding in findings}):
        in_round = [finding for finding in findings if finding.round == number]
        document_id = next((f.document_id for f in in_round if f.document_id), None)
        if document_id and document_id not in names:
            document = db.get(Document, document_id)
            names[document_id] = document.name if document else ""

        summaries.append(
            RoundSummary(
                round=number,
                document_id=document_id,
                document_name=names.get(document_id) if document_id else None,
                total=len(in_round),
                settled=sum(
                    1
                    for finding in findings
                    if finding.round == number - 1 and finding.settled_in_round == number
                ),
                still_open=sum(1 for finding in in_round if finding.carried_from_id),
                newly_raised=sum(
                    1 for finding in in_round if not finding.carried_from_id and number > 1
                ),
            )
        )
    return summaries


@router.post("/findings/{finding_id}/decision", response_model=FindingOut, dependencies=[Assigned])
def decide_finding(
    finding_id: uuid.UUID, payload: FindingDecision, db: Db, principal: CurrentUser
) -> ReviewFinding:
    """A suggestion is a draft until a named person accepts it.

    What may be conceded is decided by the authority matrix and nothing else.
    """
    finding = db.get(ReviewFinding, finding_id)
    if finding is None:
        raise NotFound("That finding was not found.")
    matter = db.get(Matter, finding.matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That finding was not found.")
    access.ensure_matter(db, principal, matter, "That finding was not found.")

    authority = AuthorityLevel(finding.required_authority)
    rule = AUTHORITY_MATRIX[authority]

    # The authority matrix, and only the authority matrix.
    #
    # There used to be a second rule here: legal staff, and nobody else,
    # could clear a minor finding on a tier 2 matter that matched a
    # pre-approved fallback. It was the matrix written again and worse, hard
    # coded to one severity and one tier, and it existed only because the role
    # below it existed. The department is staff and a lead; what may be
    # conceded is decided by the weight of the concession, which is what the
    # matrix is for.
    if not principal.has_role(*rule["roles"]):
        raise Forbidden(f"Conceding this point requires {rule['label']}.")

    if finding.matches_preapproved_fallback:
        finding.clearance_rule = (
            f"Matches a pre-approved fallback, cleared at {rule['label'].lower()} authority."
        )

    edited = (payload.edited_text or "").strip()
    if payload.decision == "edited" and not edited:
        raise Refused(
            "That decision cannot be recorded.",
            [
                "Accepting with an edit means recording the wording you are accepting. "
                "Either supply the edited text or accept the suggestion as it stands."
            ],
        )
    if edited and edited == (finding.suggested_redline or "").strip():
        # Same words as the suggestion. It was accepted, not edited, and the
        # record should say which, because attribution differs between them.
        payload.decision = "accepted"
        edited = ""

    finding.decision = payload.decision
    finding.edited_text = edited or None
    finding.decided_by_id = uuid.UUID(principal.user_id)
    finding.decided_at = datetime.now(UTC)
    db.flush()
    still_pending = db.execute(
        select(func.count(ReviewFinding.id)).where(
            ReviewFinding.matter_id == finding.matter_id,
            ReviewFinding.decision == "pending",
        )
    ).scalar_one()
    if not still_pending:
        notifications.resolve(db, kinds=["findings_raised"], target_id=finding.matter_id)

    # A concession, indexed at the moment it is made. Only accepted findings:
    # a rejection is the house holding a position memory already knows from the
    # playbook, and indexing every complaint would bury the concessions.
    memory.index_finding(db, finding, entity=matter.entity, matter=matter)

    if finding.interaction_id:
        from app.ai.gateway import record_human_decision

        record_human_decision(
            db,
            finding.interaction_id,
            payload.decision,
            uuid.UUID(principal.user_id),
            payload.reason,
        )

    audit.record(
        db,
        action="finding_decided",
        object_type="review_finding",
        object_id=str(finding.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity if matter else None,
        matter_id=finding.matter_id,
        principal=principal,
        reason=payload.reason,
        related_type="document",
        related_id=str(finding.document_id) if finding.document_id else None,
        after_state={
            "decision": payload.decision,
            "authority": authority.value,
            "edited": bool(finding.edited_text),
        },
    )
    return finding


@router.post(
    "/documents/{document_id}/recheck",
    response_model=DocumentOut,
    dependencies=[Assigned],
)
def recheck_document(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> DocumentOut:
    """Run the mechanical checks again over a document already assembled.

    The checks are computed at generation and stored, so a document assembled
    before a check was corrected keeps the finding the correction removed.
    Regenerating does not clear it either: the same blocks produce the same
    hash, and generation returns the document that already exists rather than
    building a second identical one.

    Safe to re-run because the checks are what was observed about the document,
    not part of it. They are outside the content hash, so nothing that was
    approved or signed against that hash changes, and an executed copy is
    refused outright rather than touched at all.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    document = db.get(Document, document_id)
    if document is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    if document.immutable:
        raise Conflict(
            "This is the executed copy. What was observed about it at execution is part "
            "of the record and is not recomputed later."
        )

    expected = _expected_parties(db, document)
    before = [check.get("name") for check in document.consistency_checks or []]
    data = None
    if document.storage_key:
        try:
            data = storage.store.get(document.storage_key)
        except storage.DocumentMissing:
            data = None
    if data is not None:
        ours = document.document_type != DocumentType.COUNTERPARTY.value
        checks = _file_checks(data, expected, ours)
    else:
        checks = structure_checks.for_blocks(document.blocks or [], expected or None)

    document.consistency_checks = [check.as_dict() for check in checks]
    document.open_items = [
        f"{check.name.replace('_', ' ')}: {item}"
        for check in checks
        if not check.passed
        for item in check.items
    ]

    audit.record(
        db,
        action="document_rechecked",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        before_state={"checks": before},
        after_state={
            "failed": [check.name for check in checks if not check.passed],
            "hash_unchanged": document.content_hash,
        },
    )
    db.flush()
    return _to_out(document)


@router.post("/matters/{matter_id}/auto-issue", status_code=201, dependencies=[Assigned])
def auto_issue(
    matter_id: uuid.UUID,
    payload: AutoIssueRequest,
    db: Db,
    principal: CurrentUser,
) -> dict:
    """Issue a tier 1 document without a drafting cycle, LOP-M04-US-04.

    Auto-issue is deterministic assembly plus a signature request, nothing more.
    Every reason it might not be safe is checked first, and the issued document
    joins the monthly quality sample so automation stays under review.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")

    request_type = db.get(RequestType, matter.request_type_id) if matter.request_type_id else None
    version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == payload.template_reference)
    ).scalar_one_or_none()
    if version is None:
        raise NotFound("That template version was not found.")

    requested_changes.refuse_signature_while_open(db, matter.id)
    document = generate_document(
        GenerateRequest(
            matter_id=matter.id,
            template_reference=payload.template_reference,
            facts=payload.facts,
            name=payload.name,
        ),
        db,
        principal,
    )

    record = db.get(Document, document.id)
    outstanding = len(
        list(
            db.execute(
                select(Approval).where(
                    Approval.matter_id == matter.id,
                    Approval.decision == ApprovalDecision.PENDING.value,
                )
            ).scalars()
        )
    )

    eligibility = autoissue.assess(
        auto_issue_configured=bool(request_type and request_type.tier_1_auto_issue),
        risk_tier=matter.risk_tier,
        template_status=version.status,
        template_effective_date=version.effective_date,
        novel_clause_count=record.novel_clause_count,
        open_items=record.open_items or [],
        outstanding_approvals=outstanding,
        counterparty_complete=matter.counterparty_id is not None,
    )
    if not eligibility.permitted:
        audit.record(
            db,
            action="auto_issue_refused",
            object_type="matter",
            object_id=matter.number,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter.entity,
            result="failure",
            detail="; ".join(eligibility.reasons),
        )
        raise Refused("This document cannot be auto-issued.", list(eligibility.reasons))

    signature = SignatureRequest(
        matter_id=matter.id,
        document_id=record.id,
        document_hash=record.content_hash,
        provider="internal",
        external_reference=f"SIG-{uuid.uuid4().hex[:12]}",
        signers=payload.signers,
        status="sent",
        requested_by_id=uuid.UUID(principal.user_id),
    )
    db.add(signature)

    matter.status = MatterState.AWAITING_SIGNATURE.value
    matter.next_action = "Awaiting signature, issued automatically"

    sample = QualitySample(
        entity=matter.entity,
        period=autoissue.sample_period(),
        object_type="document",
        object_reference=record.content_hash,
        reason=(
            f"Tier 1 auto-issue on {matter.number} from {version.reference} with no "
            "human review at the point of issue."
        ),
    )
    db.add(sample)

    audit.record(
        db,
        action="document_auto_issued",
        object_type="document",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={
            "matter": matter.number,
            "template": version.reference,
            "signature_reference": signature.external_reference,
            "quality_sample_period": sample.period,
        },
    )

    return {
        "document_id": str(record.id),
        "content_hash": record.content_hash,
        "signature_reference": signature.external_reference,
        "quality_sample_period": sample.period,
        "message": (
            f"{matter.number} was issued from {version.reference} without a drafting "
            "cycle and sent for signature. It is in the quality sample for "
            f"{sample.period}."
        ),
    }


@router.get("/quality-sample")
def quality_sample(
    db: Db, principal: CurrentUser, entity: WorkingEntity, period: str | None = None
) -> list[dict]:
    """What tier 1 automation issued, and whether anyone has looked at it yet."""
    principal.require_role(Role.HEAD_OF_LEGAL, Role.COUNSEL, Role.AUDITOR)

    stmt = select(QualitySample).where(QualitySample.entity == entity)
    if period:
        stmt = stmt.where(QualitySample.period == period)
    return [
        {
            "id": str(row.id),
            "period": row.period,
            "object_type": row.object_type,
            "object_reference": row.object_reference,
            "reason": row.reason,
            "reviewed": row.reviewed,
            "outcome": row.outcome,
            "notes": row.notes,
            "created_at": row.created_at,
        }
        for row in db.execute(stmt.order_by(QualitySample.created_at.desc())).scalars()
    ]


@router.post("/quality-sample/{sample_id}/review")
def review_sample(
    sample_id: uuid.UUID,
    outcome: str,
    db: Db,
    principal: CurrentUser,
    notes: str | None = None,
) -> Ack:
    principal.require_role(Role.HEAD_OF_LEGAL, Role.COUNSEL)

    sample = db.get(QualitySample, sample_id)
    if sample is None:
        raise NotFound("That sample was not found.")
    if outcome not in {"sound", "minor_issue", "material_issue"}:
        raise Refused(
            "That outcome is not recognised.",
            ["Record the outcome as sound, minor_issue or material_issue."],
        )

    from app.services import quality as quality_service

    quality_service.review_sample(
        db, principal, sample, outcome=outcome, notes=notes
    )
    return Ack(message=f"Sample recorded as {outcome.replace('_', ' ')}.")

"""AI capability endpoints, M05, M06, M09 and M10."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from app.ai import retrieval
from app.ai.capabilities import REGISTRY
from app.ai.envelope import Source
from app.ai.gateway import (
    CapabilityCall,
    fit,
    invoke,
    record_human_decision,
    without_citations,
)
from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, NotFound, Refused, ValidationFailed
from app.db.models.ai import AIInteraction
from app.db.models.contract import Contract, Obligation
from app.db.models.conversation import Conversation, ConversationTurn
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document, ReviewFinding
from app.db.models.governance import Communication, ExtractedValue
from app.db.models.intake import Attachment
from app.db.models.library import Clause, Playbook, PlaybookVersion
from app.db.models.matter import DecisionRecord, Matter
from app.db.models.organisation import User
from app.domain.enums import (
    CommunicationClass,
    DataClass,
    DocumentType,
    MatterState,
    ObligationStatus,
    RiskTier,
    Role,
    Severity,
    VersionStatus,
)
from app.schemas.common import Ack
from app.schemas.governance import (
    AnswerOut,
    AskRequest,
    CommunicationOut,
    ConfirmFromInbox,
    ConversationBrief,
    ConversationMessage,
    ConversationOut,
    ConversationTurnOut,
    CorrectClassification,
    ExtractionDecision,
    NewConversation,
    PositionHistoryEntry,
    PositionHistoryOut,
    RenameConversation,
    SourceOut,
)
from app.schemas.matters import FindingOut, ObligationOut
from app.services import notifications, redline, sequences, storage

MESSAGE_NOT_FOUND = "That message was not found."

router = APIRouter(prefix="/ai", tags=["ai"])


def _call(capability_code: str, **kwargs) -> CapabilityCall:
    spec = REGISTRY[capability_code]
    return CapabilityCall(
        capability_code=capability_code,
        system=spec["system"],
        output_schema=spec["schema"],
        schema_name=spec["schema_name"],
        substantive=spec["substantive"],
        **kwargs,
    )


def _message_source(record: Communication) -> Source:
    """The message a mailbox capability reads, named as its grounding.

    Classifying or extracting from one email answers from that email, not from
    the clause library, so the email is the source. Without it every answer
    was refused as having no retrieved source while holding the message it
    had just read, which is the case the gateway's subject exists for.
    """
    return Source(
        reference=f"MSG-{str(record.id)[:8].upper()}",
        kind="correspondence",
        detail=f"{record.sender}, {record.received_at:%d %b %Y}",
        quote=record.external_id,
    )


def _house_style(db, counterparty=None):
    """Load the configured house style, and treat the counterparty legal name as
    a party that earns its short form after the first mention."""
    from app.db.models.organisation import ConfigSetting
    from app.services.style import HouseStyle

    values: dict = {}
    for row in db.execute(
        select(ConfigSetting).where(
            ConfigSetting.area == "house_style", ConfigSetting.active.is_(True)
        )
    ).scalars():
        values[row.key] = (
            row.value.get("value", row.value) if isinstance(row.value, dict) else row.value
        )

    style = HouseStyle.from_config(values)
    if counterparty is not None and counterparty.trading_names:
        style.party_short_names = {
            **style.party_short_names,
            counterparty.legal_name: counterparty.trading_names[0],
        }
    return style


#: Who may ask. The legal team and management, which is who the screen is for.
#:
#: Management was missing, so the people who most often want to know what we
#: normally accept could not ask. Row-level security still applies underneath:
#: a restricted matter is absent from the candidate set for anyone not named on
#: it, whatever their role, which is a rule about one kind of record rather
#: than a barrier around the feature.
def _prose(output: dict) -> str:
    """The answer as the reader sees it.

    Answers used to come back as a list of paragraphs, each with its citations
    attached to the end of it. The shape produced the writing: a stack of
    disconnected sentences, every one of them ending in a pill, reading like a
    report rather than like somebody answering a question. Markdown lets the
    answer be written the way it would be said.

    Older turns are kept readable, because a thread stays in the record and a
    conversation from last month should not become blank.
    """
    written = (output.get("answer") or "").strip()
    if written:
        return written
    return "\n\n".join(
        " ".join(
            filter(
                None,
                [
                    paragraph.get("text", "").strip(),
                    " ".join(f"[{cite}]" for cite in paragraph.get("cites", [])),
                ],
            )
        )
        for paragraph in output.get("paragraphs", [])
    ).strip()


ASK_RECORDS = 40
ASK_POOL = 80

DRAFTING_SOURCE_TYPES = ["clause", "template", "decision", "playbook"]

ASK_ROLES = (
    Role.COUNSEL,
    Role.HEAD_OF_LEGAL,
    Role.MANAGEMENT,
)

NOTHING_RETRIEVED = (
    "No record you are able to open supports an answer to that question. "
    "Where a restricted matter is in scope, no title, snippet or citation "
    "from it can appear here, and the attempt is logged."
)

FILTERED_FIRST = (
    "Retrieval filters by entity, role and matter access before ranking, so "
    "records outside your access never enter the candidate set."
)

# A follow-up carries its subject in the turn before it. Retrieval reads one
# string, so a short question is searched together with the one it follows;
# a question that stands on its own is searched on its own, because folding an
# unrelated earlier question into it would drag the wrong records in.
UNTITLED = "New conversation"

FOLLOW_UP_WORDS = frozenset(
    {"it", "that", "this", "they", "them", "those", "these", "he", "she", "there", "same"}
)


def _is_follow_up(question: str) -> bool:
    words = question.lower().replace("?", " ").split()
    if not words:
        return False
    return len(words) <= 8 or bool(FOLLOW_UP_WORDS.intersection(words[:4]))


def _transcript(history: list[tuple[str, str]]) -> str:
    """The recent thread, as the model sees it.

    Only the question and the first paragraph of each answer. Replaying whole
    answers back into the prompt crowds out the retrieved records, which are
    the only thing a citation can come from.
    """
    lines: list[str] = []
    for question, answer in history[-6:]:
        lines.append(f"Earlier question: {question}")
        if answer:
            lines.append(f"Answer given: {answer[:400]}")
    return "\n".join(lines)


def _answer(
    db,
    principal,
    entity: str,
    question: str,
    *,
    matter_id: uuid.UUID | None = None,
    source_types: list[str] | None = None,
    history: list[tuple[str, str]] | None = None,
) -> AnswerOut:
    """One cited answer, M10.

    Any statement without a citation is suppressed rather than shown. Retrieval
    filters by entity, role and matter access before ranking, so a restricted
    record never enters the candidate set.
    """
    history = history or []
    query = question
    if history and _is_follow_up(question):
        query = f"{history[-1][0]} {question}"

    # How much the model gets to read.
    #
    # Eight was the cap, and it was the cap on the answer: a twelve-clause
    # agreement plus the house positions it touches plus the decisions behind
    # them does not fit in eight records, so an answer about a whole contract
    # was assembled from a fraction of it and read as though the model were
    # being terse. It was being accurate about what it had been handed.
    #
    # The ceiling now is what a model can hold and read carefully, not what is
    # cheap. A question about one agreement should reach every clause of it.
    within = None
    if not principal.has_role(Role.COUNSEL, Role.HEAD_OF_LEGAL):
        source_types = [t for t in (source_types or ["contract"]) if t == "contract"] or [
            "contract"
        ]
        within = access.matters_of(principal)
    chunks = retrieval.retrieve(
        db,
        query,
        entity,
        source_types=source_types or None,
        matter_id=matter_id,
        limit=ASK_RECORDS,
        candidate_pool=ASK_POOL,
        within=within,
    )

    if not chunks:
        return AnswerOut(
            interaction_id="",
            question=question,
            refused=True,
            refusal_reason=NOTHING_RETRIEVED,
            note=FILTERED_FIRST,
        )

    user_content = f"Question: {question}"
    if history:
        user_content = f"{_transcript(history)}\n\nQuestion: {question}"

    envelope = invoke(
        db,
        _call(
            "clause_retrieval_answer",
            entity=entity,
            data_class=DataClass.CONFIDENTIAL,
            user_content=user_content,
            context=chunks,
            matter_id=matter_id,
            user_id=uuid.UUID(principal.user_id),
            input_summary=question[:200],
        ),
    )

    if envelope.refused:
        return AnswerOut(
            interaction_id=envelope.interaction_id,
            question=question,
            refused=True,
            refusal_reason=envelope.refusal_reason,
        )

    return AnswerOut(
        interaction_id=envelope.interaction_id,
        question=question,
        answer=_prose(envelope.output),
        sources=[
            SourceOut(
                **source.model_dump(
                    include={
                        "reference",
                        "kind",
                        "detail",
                        "quote",
                        "document_id",
                        "document_version",
                        "clause_code",
                        "clause_version",
                    }
                )
            )
            for source in envelope.sources
        ],
        note=envelope.output.get("note"),
        suppressed_statements=int(envelope.output.get("suppressed_statements", 0)),
    )


@router.post("/ask")
def ask(payload: AskRequest, db: Db, principal: CurrentUser, entity: WorkingEntity) -> AnswerOut:
    """A single cited answer, with no thread behind it.

    Kept for callers that want one question answered and nothing kept. The
    conversation endpoints below are the same answer with a record of it.
    """
    principal.require_role(*ASK_ROLES)
    return _answer(
        db,
        principal,
        entity,
        payload.question,
        matter_id=payload.matter_id,
        source_types=payload.source_types,
    )


def _title_from(question: str) -> str:
    """A thread names itself from its first question.

    Cut on a word boundary rather than mid-word, because a list of threads is
    read at a glance and a truncated word reads as a fault.
    """
    cleaned = " ".join(question.split())
    if not cleaned:
        return UNTITLED
    if len(cleaned) <= 60:
        return cleaned.rstrip("?.,;: ") or UNTITLED
    cut = cleaned[:60].rsplit(" ", 1)[0]
    return f"{cut.rstrip('?.,;: ')}..."


def _model_title(db, entity: str, principal, question: str) -> str:
    """Let the model name the thread from the question that opened it.

    A list of threads is read at a glance, and the first sentence somebody
    typed is a poor label for one: "Tell me about the Zamfara Agritech
    agreement" says the same thing as every other row that begins "Tell me
    about". A name says what the thread is about.

    It falls back to the question if the call fails. A thread that could not be
    named is still a thread, and refusing to open it over a label would be
    absurd.
    """
    try:
        envelope = invoke(
            db,
            _call(
                "conversation_title",
                entity=entity,
                data_class=DataClass.CONFIDENTIAL,
                user_content=f"Name the thread that opens with this question.\n\n{question}",
                user_id=uuid.UUID(principal.user_id),
                input_summary="Conversation title",
            ),
        )
        if envelope.refused:
            return _title_from(question)
        named = " ".join(str(envelope.output.get("title") or "").split())
        return named.strip("\"'.,;: ")[:200] or _title_from(question)
    except Exception:
        return _title_from(question)


def _load_conversation(db, conversation_id: uuid.UUID) -> Conversation:
    """Row-level security already limits this to the caller's own threads, so a
    row that is not returned is indistinguishable from one that never existed.
    That is the intended answer."""
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise NotFound("That conversation was not found.")
    return conversation


def _brief(conversation: Conversation, db) -> ConversationBrief:
    matter = db.get(Matter, conversation.matter_id) if conversation.matter_id else None
    return ConversationBrief(
        id=conversation.id,
        entity=conversation.entity,
        title=conversation.title,
        matter_id=conversation.matter_id,
        matter_number=matter.number if matter else None,
        message_count=conversation.message_count,
        last_message_at=conversation.last_message_at,
        created_at=conversation.created_at,
    )


def _turn_out(turn: ConversationTurn) -> ConversationTurnOut:
    return ConversationTurnOut(
        id=turn.id,
        sequence=turn.sequence,
        question=turn.question,
        answer=AnswerOut(**turn.answer) if turn.answer else None,
        created_at=turn.created_at,
    )


def _full(conversation: Conversation, db) -> ConversationOut:
    brief = _brief(conversation, db)
    return ConversationOut(
        **brief.model_dump(),
        turns=[_turn_out(turn) for turn in conversation.turns],
    )


@router.get("/conversations")
def list_conversations(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ConversationBrief]:
    """The caller's own threads in this entity, most recently used first."""
    principal.require_role(*ASK_ROLES)
    rows = db.execute(
        select(Conversation)
        .where(
            Conversation.entity == entity,
            Conversation.owner_id == uuid.UUID(principal.user_id),
            Conversation.archived.is_(archived),
        )
        .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())
        .limit(limit)
    ).scalars()
    return [_brief(row, db) for row in rows]


@router.post("/conversations", status_code=201)
def open_conversation(
    payload: NewConversation, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> ConversationOut:
    """Open a thread, optionally answering its first question in the same call."""
    principal.require_role(*ASK_ROLES)

    first = (payload.question or "").strip()
    conversation = Conversation(
        entity=entity,
        owner_id=uuid.UUID(principal.user_id),
        matter_id=payload.matter_id,
        title=(
            (payload.title or "").strip()
            or (_model_title(db, entity, principal, first) if first else UNTITLED)
        ),
    )
    db.add(conversation)
    db.flush()

    audit.record(
        db,
        action="conversation.open",
        object_type="ai_conversation",
        object_id=str(conversation.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        detail=conversation.title,
    )

    if first:
        _append_turn(db, principal, entity, conversation, first, [])

    # Built before the commit. The session GUCs that row-level security reads
    # are set with SET LOCAL, so they end with the transaction: a refresh after
    # the commit runs with no identity and the policy hides the caller's own
    # new row.
    db.refresh(conversation)
    result = _full(conversation, db)
    db.commit()
    return result


def _append_turn(
    db,
    principal,
    entity: str,
    conversation: Conversation,
    question: str,
    source_types: list[str],
) -> ConversationTurn:
    history = [
        (
            turn.question,
            _prose(turn.answer or {}),
        )
        for turn in conversation.turns
    ]
    answer = _answer(
        db,
        principal,
        entity,
        question,
        matter_id=conversation.matter_id,
        source_types=source_types,
        history=history,
    )

    turn = ConversationTurn(
        conversation_id=conversation.id,
        sequence=conversation.message_count + 1,
        question=question,
        answer=answer.model_dump(mode="json"),
        interaction_id=answer.interaction_id or None,
        refused=answer.refused,
    )
    db.add(turn)
    conversation.message_count += 1
    conversation.last_message_at = datetime.now(UTC)
    db.flush()
    return turn


@router.get("/conversations/{conversation_id}")
def read_conversation(
    conversation_id: uuid.UUID, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> ConversationOut:
    principal.require_role(*ASK_ROLES)
    del entity
    return _full(_load_conversation(db, conversation_id), db)


@router.post("/conversations/{conversation_id}/messages")
def send_message(
    conversation_id: uuid.UUID,
    payload: ConversationMessage,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> ConversationTurnOut:
    """Ask the next question in a thread.

    The thread so far is put to the model as context, so a follow-up that says
    "that clause" resolves. It never becomes a source: a citation can only come
    from a retrieved record.
    """
    principal.require_role(*ASK_ROLES)
    conversation = _load_conversation(db, conversation_id)

    question = payload.question.strip()
    if not question:
        raise Refused("There is no question to answer.")

    if conversation.message_count == 0 and conversation.title == UNTITLED:
        conversation.title = _model_title(db, entity, principal, question)

    turn = _append_turn(db, principal, entity, conversation, question, payload.source_types)
    db.refresh(turn)
    result = _turn_out(turn)
    db.commit()
    return result


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: uuid.UUID,
    payload: RenameConversation,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> ConversationBrief:
    principal.require_role(*ASK_ROLES)
    del entity
    conversation = _load_conversation(db, conversation_id)
    title = " ".join(payload.title.split())[:200]
    if not title:
        raise Refused("A conversation needs a name.")
    conversation.title = title
    result = _brief(conversation, db)
    db.commit()
    return result


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: uuid.UUID, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> Ack:
    """Delete the thread, not the record of what it asked.

    The AI interaction log is written by the gateway and is not touched here,
    so every question that reached a model remains accountable after the
    transcript is gone.
    """
    principal.require_role(*ASK_ROLES)
    conversation = _load_conversation(db, conversation_id)
    audit.record(
        db,
        action="conversation.delete",
        object_type="ai_conversation",
        object_id=str(conversation.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        detail=f"{conversation.message_count} messages",
    )
    db.delete(conversation)
    db.commit()
    return Ack(message="The conversation is deleted. The AI interaction log is unaffected.")


@router.get("/positions/{category}")
def position_history(
    category: str, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> PositionHistoryOut:
    """The current house position, its fallbacks and every recorded deviation."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    clause = db.execute(
        select(Clause).where(Clause.category == category.upper())
    ).scalar_one_or_none()
    if clause is None or clause.retired_at is not None:
        raise NotFound("That clause category was not found.")

    current = max(
        (
            v
            for v in clause.versions
            if v.status == VersionStatus.APPROVED.value
            and (v.variant_id is None or entity in v.variant.entities)
        ),
        key=lambda v: (v.approval_date or date.min, v.major, v.minor),
        default=None,
    )
    if current is None:
        raise NotFound("No approved version of that clause exists.")

    deviations: list[PositionHistoryEntry] = []
    for record in db.execute(
        select(DecisionRecord)
        .where(DecisionRecord.entity == entity)
        .order_by(DecisionRecord.decided_at.desc())
    ).scalars():
        if not any(category.upper() in ref.upper() for ref in record.clause_references or []):
            continue
        matter = db.get(Matter, record.matter_id) if record.matter_id else None
        counterparty = (
            db.get(Counterparty, record.counterparty_id) if record.counterparty_id else None
        )
        deviations.append(
            PositionHistoryEntry(
                matter_number=matter.number if matter else None,
                counterparty=counterparty.legal_name if counterparty else None,
                position_taken=record.decision,
                outcome=record.reason,
                authority=record.authority_level,
                decided_at=record.decided_at,
            )
        )

    return PositionHistoryOut(
        clause_category=clause.category,
        house_position=current.house_position,
        fallbacks=current.fallbacks or [],
        unacceptable_position=current.unacceptable_position,
        deviations=deviations,
    )


@router.get("/inbox", response_model=list[CommunicationOut])
def inbox(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    view: str = Query(default="all", pattern="^(all|action|watch|handled)$"),
    state: str = Query(default="all", pattern="^(all|unread|read|starred|important|sent)$"),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[CommunicationOut]:
    """The action queue and the implied-work watch view are separate.

    ``all`` is the whole mailbox and the default. Three queues with no
    unfiltered view among them cannot answer "did that message arrive", which is
    the first question anybody asks of an inbox.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    stmt = select(Communication).where(Communication.entity == entity)
    if view == "action":
        stmt = stmt.where(Communication.handled.is_(False), Communication.implied_work.is_(False))
    elif view == "watch":
        stmt = stmt.where(Communication.handled.is_(False), Communication.implied_work.is_(True))
    elif view == "handled":
        stmt = stmt.where(Communication.handled.is_(True))

    # The mailbox's own state, as the connector last saw it. Read and unread
    # say what the mailbox says, not whether Legal has dealt with a message:
    # that is `handled`, and the two are deliberately separate filters.
    if state == "unread":
        stmt = stmt.where(Communication.mailbox_read.is_(False))
    elif state == "read":
        stmt = stmt.where(Communication.mailbox_read.is_(True))
    elif state == "sent":
        stmt = stmt.where(Communication.direction == "outbound")
    elif state in {"starred", "important"}:
        stmt = stmt.where(Communication.mailbox_labels.contains([state.upper()]))

    out = []
    for record in db.execute(
        stmt.order_by(Communication.received_at.desc()).limit(limit)
    ).scalars():
        model = CommunicationOut.model_validate(record)
        model.age_days = (datetime.now(UTC) - record.received_at).days
        out.append(model)
    return out


@router.get("/inbox/{communication_id}/attachments/{attachment_id}")
def read_mail_attachment(
    communication_id: uuid.UUID, attachment_id: uuid.UUID, db: Db, principal: CurrentUser
) -> Response:
    """The file that came in on a message.

    The message is loaded first so the caller's visibility of it is what
    decides access. An attachment carries no entity of its own, and reading it
    by its own identifier alone would step around the separation the message
    is subject to.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    record = db.get(Communication, communication_id)
    if record is None:
        raise NotFound("That message is not in your inbox.")

    attachment = db.get(Attachment, attachment_id)
    if attachment is None or attachment.communication_id != record.id:
        raise NotFound("That attachment did not arrive on this message.")

    try:
        data = storage.store.get(attachment.storage_key)
    except FileNotFoundError as exc:
        raise NotFound(
            "The record is here but the file is not in the object store. "
            "Report this: an attachment should never outlive its bytes."
        ) from exc

    audit.record(
        db,
        action="attachment_read",
        object_type="communication",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"filename": attachment.filename},
    )
    return Response(
        content=data,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{attachment.filename}"',
            "X-Content-Hash": attachment.content_hash,
        },
    )


@router.post("/classify/{communication_id}")
def classify(communication_id: uuid.UUID, db: Db, principal: CurrentUser) -> CommunicationOut:
    """Classify one message and propose a next step, M09.

    Nothing is sent and no matter is created until Legal confirms.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    record = db.get(Communication, communication_id)
    if record is None:
        raise NotFound(MESSAGE_NOT_FOUND)

    # The request types a matter can be opened as. Given the list, the model
    # proposes one of them; without it, it invented labels such as "marketing
    # communication" that no matter could be opened under.
    from app.db.models.intake import RequestType

    types = db.execute(select(RequestType).order_by(RequestType.sort_order)).scalars().all()
    menu = "\n".join(f"- {t.code}: {t.business_label}" for t in types)

    envelope = invoke(
        db,
        _call(
            "inbox_classification",
            entity=record.entity,
            data_class=DataClass.CONFIDENTIAL,
            user_content=(
                "Classify this message and propose a next step for a person to confirm.\n\n"
                "For proposed_matter_type, give exactly one of these codes, or "
                "something_else when none fits or no matter is needed:\n" + menu
            ),
            untrusted=[(f"email from {record.sender}", f"{record.subject}\n\n{record.body}")],
            subject=_message_source(record),
            user_id=uuid.UUID(principal.user_id),
            input_summary=record.subject[:200],
        ),
    )

    injection = next(
        (c for c in envelope.checks if c.name == "prompt_injection" and not c.passed), None
    )
    if injection:
        record.injection_flagged = True
        record.quarantined = True
        audit.record(
            db,
            action="prompt_injection_detected",
            object_type="communication",
            object_id=str(record.id),
            actor_label="ai gateway",
            entity=record.entity,
            result="failure",
            detail=", ".join(injection.items),
        )

    record.classification_interaction_id = envelope.interaction_id
    if envelope.refused:
        # Said, not swallowed. Returning the message unchanged made a refusal
        # look like a button that did nothing, and the reason is the one
        # thing the person needs: usually that no model is configured.
        db.commit()
        raise Refused("Classification did not run.", [envelope.refusal_reason or ""])
    if not envelope.refused:
        output = envelope.output
        record.classification = fit(output.get("classification"), 32)
        record.classification_confidence = output.get("confidence")
        record.implied_work = bool(output.get("implied_work"))
        record.implied_work_phrase = without_citations(output.get("implied_work_phrase"))
        record.proposed_acknowledgment = without_citations(output.get("acknowledgment_draft"))
        record.proposed_matter_type = fit(output.get("proposed_matter_type"), 64)
        record.proposed_priority = fit(output.get("proposed_priority"), 16)

    model = CommunicationOut.model_validate(record)
    model.age_days = (datetime.now(UTC) - record.received_at).days
    return model


@router.post("/extract/{communication_id}")
def extract(communication_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[dict]:
    """Pull the facts out, each with the sentence it came from."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    record = db.get(Communication, communication_id)
    if record is None:
        raise NotFound(MESSAGE_NOT_FOUND)

    envelope = invoke(
        db,
        _call(
            "fact_extraction",
            entity=record.entity,
            data_class=DataClass.CONFIDENTIAL,
            user_content="Extract the facts present in this message.",
            untrusted=[(f"email from {record.sender}", f"{record.subject}\n\n{record.body}")],
            subject=_message_source(record),
            user_id=uuid.UUID(principal.user_id),
            input_summary=record.subject[:200],
        ),
    )
    if envelope.refused:
        # The interaction is part of the record whatever the outcome, and a
        # raise rolls the session back, so it is committed first.
        db.commit()
        raise Refused("Extraction did not run.", [envelope.refusal_reason or ""])

    # Running it again replaces what nobody has reviewed yet and leaves every
    # decision alone. Each run used to add a full second set beside the first,
    # so the message carried every fact twice and a deadline was escalated
    # once per run. A fact already decided is not proposed again either.
    previous = db.execute(
        select(ExtractedValue).where(ExtractedValue.communication_id == record.id)
    ).scalars().all()
    decided = set()
    for old in previous:
        if old.decision == "pending":
            db.delete(old)
        else:
            decided.add((old.field_name, (old.value or "").strip().lower()))
    db.flush()

    created = []
    for item in envelope.output.get("values", []):
        field = fit(item.get("field_name"), 64) or "party"
        text = without_citations(item.get("value")) or ""
        if (field, text.strip().lower()) in decided:
            continue
        value = ExtractedValue(
            communication_id=record.id,
            field_name=field,
            value=text,
            source_sentence=item.get("source_sentence", ""),
            confidence=item.get("confidence"),
        )
        db.add(value)
        created.append(
            {
                "field_name": value.field_name,
                "value": value.value,
                "source_sentence": value.source_sentence,
                "confidence": value.confidence,
                "interaction_id": envelope.interaction_id,
            }
        )
    return created


@router.post("/extracted/{value_id}/decision")
def decide_extracted(
    value_id: uuid.UUID, payload: ExtractionDecision, db: Db, principal: CurrentUser
) -> Ack:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    # The fact is reached through its message, the same way the attachment is.
    # extracted_value is readable across entities, so its own identifier alone
    # would let a decision land on another organisation's correspondence; the
    # message is entity-scoped, and not seeing it means not deciding on it.
    value = db.get(ExtractedValue, value_id)
    message = db.get(Communication, value.communication_id) if value else None
    if value is None or message is None:
        raise NotFound("That extracted value was not found.")

    value.decision = payload.decision
    value.corrected_value = payload.corrected_value
    value.decided_by_id = uuid.UUID(principal.user_id)
    value.decided_at = datetime.now(UTC)
    return Ack(message=f"{value.field_name} recorded as {payload.decision}.")


@router.post("/inbox/{communication_id}/correct")
def correct_classification(
    communication_id: uuid.UUID,
    payload: CorrectClassification,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    """Corrections feed the evaluation set (LOP-M09-US-02)."""
    # Classification is legal's call, and only on mail in an entity the caller
    # belongs to: a correction changes what the evaluation set learns from.
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(Communication, communication_id)
    if record is None or not principal.in_entity(record.entity):
        raise NotFound(MESSAGE_NOT_FOUND)

    record.classification_corrected = True
    record.corrected_classification = CommunicationClass(payload.classification).value
    if record.classification_interaction_id:
        record_human_decision(
            db,
            record.classification_interaction_id,
            "edited",
            uuid.UUID(principal.user_id),
            f"Reclassified as {payload.classification}. {payload.reason or ''}".strip(),
        )
    return Ack(message="Correction recorded and added to the evaluation candidates.")


@router.post("/inbox/{communication_id}/confirm", status_code=201)
def confirm_from_inbox(
    communication_id: uuid.UUID,
    payload: ConfirmFromInbox,
    db: Db,
    principal: CurrentUser,
) -> dict:
    """Create a matter from correspondence, once a person confirms it."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    record = db.get(Communication, communication_id)
    if record is None:
        raise NotFound(MESSAGE_NOT_FOUND)
    if record.matter_id:
        raise Conflict("This message is already linked to a matter.")

    from app.db.models.intake import RequestType

    request_type = db.execute(
        select(RequestType).where(RequestType.code == payload.request_type_code)
    ).scalar_one_or_none()
    if request_type is None:
        raise NotFound("That request type is not available.")

    now = datetime.now(UTC)
    matter = Matter(
        number=sequences.new_matter_number(db, payload.entity, request_type.practice_code),
        entity=payload.entity,
        request_type_id=request_type.id,
        practice_code=request_type.practice_code,
        title=payload.subject or record.subject,
        responsible_lawyer_id=payload.owner_id,
        priority=payload.priority,
        risk_tier=RiskTier.TIER_2.value,
        tier_rationale=["Created from correspondence, tier to be confirmed at triage."],
        status=MatterState.ACCEPTED.value,
        next_action="Confirm tier and owner",
        sla_target_hours=request_type.sla_hours,
        sla_started_at=now,
    )
    db.add(matter)
    db.flush()

    from app.db.models.matter import MatterTransition

    db.add(
        MatterTransition(
            matter_id=matter.id,
            to_state=MatterState.ACCEPTED.value,
            actor_id=uuid.UUID(principal.user_id),
            occurred_at=now,
        )
    )

    record.matter_id = matter.id
    record.handled = True

    if record.classification_interaction_id:
        record_human_decision(
            db,
            record.classification_interaction_id,
            "accepted",
            uuid.UUID(principal.user_id),
        )

    queued = False
    if payload.send_acknowledgment and record.proposed_acknowledgment:
        from app.services import notifications

        notifications.notify(
            db,
            connector_code="mail_administrative",
            recipients=[record.sender],
            subject=f"Re: {record.subject}",
            body=record.proposed_acknowledgment,
            record_reference=matter.number,
            matter_id=matter.id,
        )
        queued = True

    audit.record(
        db,
        action="matter_created_from_correspondence",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"communication": str(record.id), "acknowledgment_queued": queued},
    )
    return {
        "matter_number": matter.number,
        "matter_id": str(matter.id),
        "acknowledgment_queued": queued,
        "message": (
            "Matter created from correspondence. "
            + (
                "The administrative acknowledgment is queued for your send."
                if queued
                else "No acknowledgment was sent."
            )
        ),
    }


@router.post("/draft/{matter_id}", status_code=201, dependencies=[Assigned])
def first_draft(matter_id: uuid.UUID, brief: str, db: Db, principal: CurrentUser) -> dict:
    """A grounded first draft for a bespoke agreement, M05."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    from app.services.party_details import require_linked_counterparty

    require_linked_counterparty(matter)

    agreement_type = None
    if matter.request_type_id:
        from app.db.models.intake import RequestType

        request_type = db.get(RequestType, matter.request_type_id)
        if request_type:
            agreement_type = request_type.agreement_type
            if not request_type.drafting_enabled:
                raise Refused(
                    "Drafting is not enabled for this agreement type.",
                    [
                        "Availability is configurable per request type and tier, and this "
                        "type is switched off."
                    ],
                )

    chunks = retrieval.retrieve(
        db,
        f"{matter.title} {brief}",
        matter.entity,
        source_types=DRAFTING_SOURCE_TYPES,
        limit=12,
    )

    counterparty = db.get(Counterparty, matter.counterparty_id) if matter.counterparty_id else None

    envelope = invoke(
        db,
        _call(
            "ai_first_draft",
            entity=matter.entity,
            data_class=DataClass(matter.classification),
            user_content=(
                f"Matter {matter.number}, {matter.title}.\n"
                f"Counterparty: {counterparty.legal_name if counterparty else 'not recorded'}.\n"
                f"Agreement type: {agreement_type or 'not recorded'}.\n\n"
                f"Brief from legal:\n{brief}"
            ),
            context=chunks,
            matter_id=matter.id,
            user_id=uuid.UUID(principal.user_id),
            risk_tier=RiskTier(matter.risk_tier),
            agreement_type=agreement_type,
            input_summary=brief[:200],
        ),
    )
    if envelope.refused:
        raise Refused("No draft was produced.", [envelope.refusal_reason or ""])

    from app.services.checks import Clause as CheckClause
    from app.services.checks import run_all
    from app.services.hashing import content_hash
    from app.services.style import enforce

    clauses = envelope.output.get("clauses", [])
    checks = run_all(
        [
            CheckClause(
                number=c.get("number", ""), heading=c.get("heading", ""), text=c.get("text", "")
            )
            for c in clauses
        ],
        [counterparty.legal_name] if counterparty else None,
    )

    blocks = [
        {
            "key": f"b{index}",
            "number": c.get("number", str(index)),
            "heading": c.get("heading", ""),
            "text": c.get("text", ""),
            "provenance": c.get("provenance", "novel"),
            "source_reference": c.get("source_reference") or None,
            "novel": c.get("provenance") == "novel",
        }
        for index, c in enumerate(clauses, start=1)
    ]

    blocks, style_report = enforce(blocks, _house_style(db, counterparty))

    open_items = list(envelope.output.get("open_items", []))
    open_items.extend(
        f"{check.name.replace('_', ' ')}: {item}"
        for check in checks
        if not check.passed
        for item in check.items
    )

    document = Document(
        matter_id=matter.id,
        entity=matter.entity,
        name=envelope.output.get("title") or f"First draft, {matter.title}",
        document_type=DocumentType.DRAFT.value,
        version=1
        + len(list(db.execute(select(Document).where(Document.matter_id == matter.id)).scalars())),
        clause_versions=[b["source_reference"] for b in blocks if b["source_reference"]],
        blocks=blocks,
        content_hash=content_hash(blocks),
        classification=matter.classification,
        generated_by_id=uuid.UUID(principal.user_id),
        generated_at=datetime.now(UTC),
        novel_clause_count=sum(1 for b in blocks if b["novel"]),
        open_items=open_items,
        style_report=style_report,
        consistency_checks=[c.as_dict() for c in checks],
        ai_proposed=True,
        input_values={"ai_interaction_id": envelope.interaction_id},
    )
    db.add(document)
    db.flush()

    audit.record(
        db,
        action="ai_draft_proposed",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        related_type="document",
        related_id=str(document.id),
        after_state={"interaction_id": envelope.interaction_id, "version": document.version},
    )

    return {
        "document_id": str(document.id),
        "ai_proposed": True,
        "interaction_id": envelope.interaction_id,
        "novel_clause_count": document.novel_clause_count,
        "open_items": open_items,
        "style_report": style_report,
        "prior_positions": envelope.output.get("prior_positions", []),
        "sources": [s.model_dump() for s in envelope.sources],
        "checks": [c.as_dict() for c in checks],
        "requires_human": True,
        "required_role": envelope.required_role,
    }


class DraftDecision(BaseModel):
    decision: str
    reason: str | None = None


def _linked_interaction(db, document: Document):
    stored = (document.input_values or {}).get("ai_interaction_id")
    if stored:
        found = db.execute(
            select(AIInteraction).where(AIInteraction.interaction_id == stored)
        ).scalar_one_or_none()
        if found is not None:
            return found
    if document.matter_id:
        return (
            db.execute(
                select(AIInteraction)
                .where(
                    AIInteraction.matter_id == document.matter_id,
                    AIInteraction.capability_code == "ai_first_draft",
                )
                .order_by(AIInteraction.created_at.desc())
            )
            .scalars()
            .first()
        )
    return None


@router.post("/drafts/{document_id}/accept", dependencies=[Assigned])
def decide_ai_draft(
    document_id: uuid.UUID, payload: DraftDecision, db: Db, principal: CurrentUser
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    document = db.get(Document, document_id)
    if document is None or not principal.in_entity(document.entity):
        raise NotFound("That draft was not found.")
    from app.core import access

    access.ensure_document(db, principal, document, "That draft was not found.")

    decision = (payload.decision or "").strip()
    if decision not in {"accept", "reject"}:
        raise ValidationFailed(
            "A draft decision is required.",
            {"decision": "Use accept or reject."},
        )
    reason = (payload.reason or "").strip()
    if decision == "reject" and not (10 <= len(reason) <= 2000):
        raise ValidationFailed(
            "A reason is required to reject an AI draft.",
            {"reason": "Give a reason between 10 and 2000 characters."},
        )
    if decision == "accept" and len(reason) > 2000:
        raise ValidationFailed(
            "That reason is too long.",
            {"reason": "Use at most 2000 characters."},
        )

    values = dict(document.input_values or {})
    if not document.ai_proposed or document.accepted_at is not None or values.get("ai_rejected"):
        raise Conflict("That draft is not an undecided AI draft.")

    now = datetime.now(UTC)
    actor_id = uuid.UUID(principal.user_id)
    if db.get(User, actor_id) is None:
        actor_id = None
    matter = db.get(Matter, document.matter_id) if document.matter_id else None

    if decision == "accept":
        document.ai_proposed = False
        document.accepted_by_id = actor_id
        document.accepted_at = now
        if matter is not None:
            from app.domain.state_machine import can_transition

            current = MatterState(matter.status)
            previous = (
                MatterState(matter.state_before_hold) if matter.state_before_hold else None
            )
            if can_transition(current, MatterState.DRAFTING, previous):
                from app.db.models.matter import MatterTransition

                matter.status = MatterState.DRAFTING.value
                db.add(
                    MatterTransition(
                        matter_id=matter.id,
                        from_state=current.value,
                        to_state=MatterState.DRAFTING.value,
                        reason=reason or None,
                        actor_id=actor_id,
                        occurred_at=now,
                        clock_running=True,
                    )
                )
    else:
        values["ai_rejected"] = True
        values["ai_rejected_by_id"] = str(principal.user_id)
        values["ai_rejected_at"] = now.isoformat()
        values["ai_rejection_reason"] = reason
        document.input_values = values
        document.open_items = [
            *(document.open_items or []),
            f"AI proposal rejected by {principal.name}: {reason}",
        ]

    interaction = _linked_interaction(db, document)
    if interaction is not None:
        record_human_decision(
            db,
            interaction.interaction_id,
            "accepted" if decision == "accept" else "rejected",
            actor_id,
            reason or None,
        )

    audit.record(
        db,
        action="ai_draft_accepted" if decision == "accept" else "ai_draft_rejected",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        matter_id=document.matter_id,
        principal=principal,
        reason=reason or None,
        related_type="document",
        related_id=str(document.id),
        after_state={
            "decision": decision,
            "matter_status": matter.status if matter is not None else None,
            "ai_proposed": document.ai_proposed,
        },
    )

    return {
        "document_id": str(document.id),
        "decision": decision,
        "ai_proposed": document.ai_proposed,
        "accepted_by_id": str(document.accepted_by_id) if document.accepted_by_id else None,
        "accepted_at": document.accepted_at.isoformat() if document.accepted_at else None,
        "matter_status": matter.status if matter is not None else None,
        "interaction_id": interaction.interaction_id if interaction is not None else None,
    }


def _matter_agreement_type(db, matter: Matter) -> str | None:
    if matter.agreement_type:
        return matter.agreement_type
    if not matter.request_type_id:
        return None
    from app.db.models.intake import RequestType

    request_type = db.get(RequestType, matter.request_type_id)
    return request_type.agreement_type if request_type else None


def _review_playbooks(db, matter: Matter) -> list[Playbook]:
    from app.api.v1.library import playbooks_for

    return [
        playbook
        for playbook in playbooks_for(db, _matter_agreement_type(db, matter), matter.entity)
        if playbook.active
    ]


@router.get("/review/{matter_id}/playbooks")
def review_playbooks(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[dict]:
    """The playbooks a review of this matter can run against, one per sub-type."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    return [
        {
            "id": str(p.id),
            "name": p.name,
            "subtype": p.subtype,
            "version": p.version,
            "confirmed": p.id == matter.review_playbook_id,
        }
        for p in _review_playbooks(db, matter)
    ]


def _playbook_positions(db, playbook: Playbook, entity: str) -> str:
    """The house positions the playbook names, stated rather than retrieved.

    Retrieval ranks by likeness, and two hundred clauses across eleven
    agreement types look alike. The playbook says exactly which versions
    apply, so those are given in full and nothing else is.
    """
    from app.db.models.library import ClausePrecedent, ClauseVariant

    codes = [r["variant"] for r in playbook.required_clauses or [] if r.get("variant")]
    if not codes:
        return ""
    variants = {
        v.code: v
        for v in db.execute(select(ClauseVariant).where(ClauseVariant.code.in_(codes))).scalars()
    }
    lines = []
    for code in codes:
        variant = variants.get(code)
        if variant is not None and variant.clause.retired_at is not None:
            continue
        current = (
            max(
                (v for v in variant.versions if v.status == VersionStatus.APPROVED.value),
                key=lambda v: (v.major, v.minor),
                default=None,
            )
            if variant
            else None
        )
        if current is None:
            continue
        entry = [f"{variant.clause.category} {current.reference}, {variant.title}"]
        if current.standard_position:
            entry.append(f"  Standard position: {current.standard_position}")
        for fallback in current.fallbacks or []:
            entry.append(
                f"  Fallback {fallback.get('rank')} ({fallback.get('required_authority')}): "
                f"{fallback.get('text')}"
            )
        if current.unacceptable_position:
            entry.append(f"  Red line: {current.unacceptable_position}")
        lines.append("\n".join(entry))

    prohibited = [
        p
        for p in db.execute(
            select(ClausePrecedent).where(
                ClausePrecedent.kind == "prohibited",
                ClausePrecedent.agreement_type.in_([playbook.agreement_type, "all"]),
                ClausePrecedent.entity_scope.in_([entity, "BOTH"]),
            )
        ).scalars()
    ]
    for precedent in prohibited:
        lines.append(f"Prohibited wording, never acceptable: {precedent.text[:1500]}")
    return "\n\n".join(lines)


@router.post(
    "/review/{matter_id}",
    response_model=list[FindingOut],
    status_code=201,
    dependencies=[Assigned],
)
def review_counterparty_paper(
    matter_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    playbook_id: uuid.UUID | None = None,
) -> list[ReviewFinding]:
    """Compare counterparty paper to the playbook and rank the difference, M06."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    matter = db.get(Matter, matter_id)
    document = db.get(Document, document_id)
    if matter is None or document is None:
        raise NotFound("That matter or document was not found.")

    # Reviewing our own generated draft against our own playbook measures the
    # template against itself and reports nothing worth acting on. The review
    # exists for their paper, so it insists on their paper.
    if document.document_type != DocumentType.COUNTERPARTY.value:
        raise Refused(
            "This document cannot be reviewed against the playbook.",
            [
                f"{document.name} was generated here from an approved template, so "
                "every clause in it is already house position. Add the counterparty's "
                "draft to this matter and review that."
            ],
        )

    agreement_type = _matter_agreement_type(db, matter)
    candidates = _review_playbooks(db, matter)
    if playbook_id is None and matter.review_playbook_id in {p.id for p in candidates}:
        playbook_id = matter.review_playbook_id
    if playbook_id is not None:
        playbook = next((p for p in candidates if p.id == playbook_id), None)
        if playbook is None:
            raise Refused(
                "This draft cannot be reviewed against that playbook.",
                ["It is not a published playbook for this matter's entity and agreement type."],
            )
    elif len(candidates) > 1:
        raise Refused(
            "Choose the playbook this draft is reviewed against.",
            [f"{p.name}" for p in candidates],
        )
    else:
        playbook = candidates[0] if candidates else None
    if playbook is None:
        raise Refused(
            "This draft cannot be reviewed.",
            [
                "No playbook is published for this agreement type. Severity ranking is "
                "meaningless without house positions and fallbacks."
            ],
        )
    current_version = (
        db.get(PlaybookVersion, playbook.current_version_id)
        if playbook.current_version_id
        else None
    )
    document.playbook_version_ref = (
        current_version.reference
        if current_version is not None
        else f"{playbook.id}-v{playbook.version}"
    )
    positions = _playbook_positions(db, playbook, matter.entity)

    chunks = retrieval.retrieve(
        db,
        f"{agreement_type} liability confidentiality data protection termination governing law",
        matter.entity,
        source_types=["clause", "playbook"],
        limit=14,
    )

    their_text = "\n\n".join(
        f"{b.get('number', '')} {b.get('heading', '')}\n{b.get('text', '')}"
        for b in document.blocks
    )

    required = "\n".join(
        f"- {c.get('category')}{' ' + c['variant'] if c.get('variant') else ''}: "
        f"{c.get('name')}, absent severity {c.get('absent_severity')}"
        for c in playbook.required_clauses
    )

    envelope = invoke(
        db,
        _call(
            "deviation_detection",
            entity=matter.entity,
            data_class=DataClass(matter.classification),
            user_content=(
                f"Playbook {playbook.name}, version {playbook.version}.\n"
                f"Clauses this playbook requires:\n{required}\n\n"
                + (f"House positions for those clauses:\n{positions}\n\n" if positions else "")
                + "Compare the counterparty draft below against the approved clauses in the "
                "retrieved material, and report both altered terms and required clauses "
                "that are absent."
            ),
            untrusted=[("counterparty draft", their_text)],
            context=chunks,
            matter_id=matter.id,
            user_id=uuid.UUID(principal.user_id),
            risk_tier=RiskTier(matter.risk_tier),
            agreement_type=agreement_type,
            input_summary=f"Review of {document.name}",
        ),
    )
    if envelope.refused:
        raise Refused("No review was produced.", [envelope.refusal_reason or ""])

    authority_by_rank = {
        1: "fallback_1",
        2: "fallback_2",
        3: "fallback_3",
    }

    # Which pass this is, and what the last one said.
    #
    # Negotiation is rounds. Their paper comes back changed, from the editor
    # here or from a fortnight in somebody else's document, and the useful
    # question is not "what is wrong with it" but what they fixed, what is
    # still open, and what they changed that nobody asked about. Reading the
    # returned paper answers all three; a person ticking off a checklist
    # answers none of them honestly.
    previous_round = (
        db.execute(
            select(func.max(ReviewFinding.round)).where(ReviewFinding.matter_id == matter.id)
        ).scalar()
        or 0
    )
    previous = list(
        db.execute(
            select(ReviewFinding)
            .where(
                ReviewFinding.matter_id == matter.id,
                ReviewFinding.round == previous_round,
            )
            .order_by(ReviewFinding.sequence)
        ).scalars()
    )
    this_round = previous_round + 1

    raised = list(envelope.output.get("findings", []))
    matched, settled = redline.carry_over(
        [
            {
                "title": earlier.title,
                "their_reference": earlier.their_reference,
                "clause_category": earlier.clause_category,
                "house_position": earlier.house_position,
            }
            for earlier in previous
        ],
        raised,
    )

    # Settled by the paper, not by anyone saying so. A point their draft no
    # longer carries is conceded, whoever conceded it and wherever.
    for index in settled:
        earlier = previous[index]
        if earlier.settled_in_round is None:
            earlier.settled_in_round = this_round

    created: list[ReviewFinding] = []
    for index, item in enumerate(raised, start=1):
        severity = Severity(item.get("severity", "material"))
        rank = int(item.get("fallback_rank") or 0)
        fallback_authority = "outside" if severity is Severity.CRITICAL else "fallback_1"
        authority = authority_by_rank.get(rank, fallback_authority)

        finding = ReviewFinding(
            matter_id=matter.id,
            document_id=document.id,
            sequence=index,
            title=fit(item.get("title"), 255) or "Finding",
            their_reference=fit(item.get("their_reference"), 64),
            clause_absent=bool(item.get("clause_absent")),
            severity=severity.value,
            clause_category=fit(item.get("clause_category"), 16),
            clause_version_ref=fit(item.get("clause_version_ref"), 32),
            their_text=without_citations(item.get("their_text")),
            house_position=without_citations(item.get("house_position")),
            suggested_redline=without_citations(item.get("suggested_redline")),
            required_authority=authority,
            matches_preapproved_fallback=bool(item.get("matches_preapproved_fallback")),
            interaction_id=envelope.interaction_id,
            round=this_round,
            carried_from_id=(
                previous[matched[index - 1]].id if (index - 1) in matched else None
            ),
            # Which clause of their paper this is about, resolved now from the
            # reference and the text the review quoted. Deterministic on
            # purpose: pointing a reviewer at the wrong clause wastes the one
            # thing the screen exists to give them, and asking a model to point
            # at the paragraph buys a confident answer with nothing behind it.
            block_key=(
                None
                if item.get("clause_absent")
                else redline.locate(
                    document.blocks,
                    item.get("their_reference"),
                    item.get("their_text"),
                )
            ),
        )
        db.add(finding)
        created.append(finding)

    matter.status = MatterState.IN_REVIEW.value
    matter.next_action = f"{len(created)} findings to clear"

    critical = sum(1 for f in created if f.severity == Severity.CRITICAL.value)
    notifications.raise_in_app(
        db,
        recipient_id=matter.responsible_lawyer_id,
        entity=matter.entity,
        kind="findings_raised",
        title=f"{len(created)} findings on {matter.number}",
        body=(
            f"{critical} critical. Every suggestion is a draft until you accept it."
            if critical
            else "Every suggestion is a draft until you accept it."
        ),
        target=notifications.Target("matter_review", matter.id, section="findings"),
        reference=matter.number,
        matter_id=matter.id,
    )

    db.flush()
    return created


@router.post("/extract-obligations/{contract_id}", status_code=201, dependencies=[Assigned])
def extract_obligations(
    contract_id: uuid.UUID, db: Db, principal: CurrentUser
) -> list[ObligationOut]:
    """Read the executed agreement and record what it requires.

    One act, repeatable. Running it again replaces the list, keeping anything
    a person opened by hand and anything already completed.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    contract = db.get(Contract, contract_id)
    if contract is None:
        raise NotFound("That contract was not found.")
    if not contract.authoritative:
        raise Refused(
            "Obligations cannot be extracted from this record.",
            [
                "Obligations derive from the executed version, not a draft. This contract "
                "is not the authoritative executed record."
            ],
        )

    document = (
        db.get(Document, contract.executed_document_id) if contract.executed_document_id else None
    )
    if document is None:
        raise NotFound("The executed copy for that contract was not found.")

    text = "\n\n".join(
        f"{b.get('number', '')} {b.get('heading', '')}\n{b.get('text', '')}"
        for b in document.blocks
    )
    chunks = retrieval.retrieve(
        db, "obligations renewal notice reporting payment", contract.entity, limit=6
    )

    envelope = invoke(
        db,
        _call(
            "obligation_extraction",
            entity=contract.entity,
            data_class=DataClass(document.classification),
            user_content=f"Executed agreement {contract.reference}. Propose its obligations.",
            untrusted=[("executed agreement", text)],
            context=chunks,
            # The agreement is what this reads and what every proposal quotes,
            # so the agreement is the source. Without this the call was refused
            # for having no grounding while holding the executed contract.
            subject=Source(
                reference=contract.reference,
                kind="executed_contract",
                detail=f"Executed {contract.executed_at:%d %b %Y}"
                if contract.executed_at
                else "Executed copy",
                quote=document.content_hash,
            ),
            matter_id=contract.matter_id,
            user_id=uuid.UUID(principal.user_id),
            input_summary=contract.reference,
        ),
    )
    if envelope.refused:
        raise Refused("No obligations were proposed.", [envelope.refusal_reason or ""])

    from datetime import date as date_type

    # Extraction is one act, repeatable, and running it again replaces the list.
    #
    # Only what extraction itself produced, which is what carries an
    # interaction_id. A renewal task somebody opened by hand is theirs and
    # survives. Anything already completed survives too: a record that someone
    # showed evidence against is not the model's to withdraw.
    superseded = list(
        db.execute(
            select(Obligation).where(
                Obligation.contract_id == contract.id,
                Obligation.interaction_id.isnot(None),
                Obligation.status != ObligationStatus.COMPLETED.value,
            )
        ).scalars()
    )
    for stale in superseded:
        db.delete(stale)
    db.flush()

    sequence = int(contract.reference.split("-")[-1])
    created: list[Obligation] = []

    for item in envelope.output.get("obligations", []):
        due = None
        raw_due = item.get("due_date") or ""
        if raw_due and not item.get("event_driven"):
            try:
                due = date_type.fromisoformat(raw_due)
            except ValueError:
                due = None

        obligation = Obligation(
            reference=sequences.new_obligation_reference(db, sequence),
            contract_id=contract.id,
            matter_id=contract.matter_id,
            entity=contract.entity,
            name=fit(without_citations(item.get("name")), 255) or "Obligation",
            description=without_citations(item.get("description")),
            obligation_type=fit(item.get("obligation_type"), 32) or "deliverable",
            source_clause=fit(without_citations(item.get("source_clause")), 64),
            source_quote=without_citations(item.get("source_quote")),
            due_date=due,
            recurrence=fit(item.get("recurrence"), 24) or "none",
            status=ObligationStatus.PROPOSED.value,
            interaction_id=envelope.interaction_id,
            decision_options=["renew", "renegotiate", "terminate", "allow_to_lapse"]
            if item.get("obligation_type") == "renewal"
            else [],
        )
        db.add(obligation)
        created.append(obligation)

    db.flush()
    return [ObligationOut.model_validate(item) for item in created]


@router.post("/interactions/{interaction_id}/decision")
def decide_interaction(
    interaction_id: str,
    decision: str,
    db: Db,
    principal: CurrentUser,
    correction: str | None = None,
) -> Ack:
    """Accept, edit or reject what a capability produced.

    The decision is the quality signal for the capability, so it is legal's to
    record, and only on an interaction in an entity the caller belongs to and,
    where it was about a matter, on a matter they can see.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    interaction = db.execute(
        select(AIInteraction).where(AIInteraction.interaction_id == interaction_id)
    ).scalar_one_or_none()
    if interaction is None or not principal.in_entity(interaction.entity):
        raise NotFound("That AI interaction was not found.")
    if interaction.matter_id and db.get(Matter, interaction.matter_id) is None:
        raise NotFound("That AI interaction was not found.")
    record_human_decision(db, interaction_id, decision, uuid.UUID(principal.user_id), correction)
    return Ack(message=f"Recorded as {decision}.")

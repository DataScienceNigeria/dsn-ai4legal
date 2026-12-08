"""Every mapped class, imported so that metadata is complete for Alembic."""

from app.db.models.ai import AIInteraction, Baseline, Capability, EvaluationRun
from app.db.models.contract import (
    Approval,
    Contract,
    ContractChangeRequest,
    ContractClosureItem,
    ContractIssue,
    Obligation,
    SignatureRequest,
)
from app.db.models.conversation import Conversation, ConversationTurn
from app.db.models.counterparty import (
    Counterparty,
    CounterpartyMergeRequest,
    CounterpartyVersion,
    Vendor,
)
from app.db.models.counterparty_round import MarkupOutcome, MarkupResponse
from app.db.models.document import Document, ReviewFinding
from app.db.models.evaluation import GoldenCase, GoldenSet
from app.db.models.governance import (
    Assessment,
    Communication,
    ComplianceItem,
    ExtractedValue,
    Mailbox,
    Product,
)
from app.db.models.intake import Attachment, Request, RequestType
from app.db.models.library import (
    Clause,
    ClausePrecedent,
    ClauseVariant,
    ClauseVersion,
    LibraryImport,
    Playbook,
    PlaybookVersion,
    Template,
    TemplateVersion,
)
from app.db.models.matter import (
    CompletionDateChange,
    ConsultantReview,
    DecisionRecord,
    EmergencyAccess,
    Matter,
    MatterAccess,
    MatterLink,
    MatterTransition,
)
from app.db.models.organisation import (
    ConfigSetting,
    Organisation,
    OrganisationSignatory,
    User,
    UserEntity,
)
from app.db.models.platform import (
    AuditEvent,
    Connector,
    EgressLog,
    IdempotencyKey,
    MemoryChunk,
    OutboxEvent,
    QualitySample,
    RetentionPolicy,
)
from app.db.models.quality import QualityChecklist, QualityFinding
from app.db.models.request_draft import RequestDraft
from app.db.models.retention import DisposalItem, LegalHold
from app.db.models.review_check import DocumentChange, GenerationFinding, GenerationReview

__all__ = [
    "AIInteraction",
    "MarkupOutcome",
    "MarkupResponse",
    "DocumentChange",
    "GenerationFinding",
    "GenerationReview",
    "Approval",
    "Assessment",
    "Attachment",
    "AuditEvent",
    "Baseline",
    "Capability",
    "Clause",
    "ClausePrecedent",
    "ClauseVariant",
    "ClauseVersion",
    "LibraryImport",
    "Communication",
    "ComplianceItem",
    "ConfigSetting",
    "CompletionDateChange",
    "ConsultantReview",
    "Connector",
    "Contract",
    "ContractChangeRequest",
    "ContractClosureItem",
    "ContractIssue",
    "Conversation",
    "ConversationTurn",
    "Counterparty",
    "CounterpartyMergeRequest",
    "CounterpartyVersion",
    "DecisionRecord",
    "DisposalItem",
    "Document",
    "EgressLog",
    "GoldenCase",
    "GoldenSet",
    "EvaluationRun",
    "ExtractedValue",
    "IdempotencyKey",
    "LegalHold",
    "Mailbox",
    "Matter",
    "EmergencyAccess",
    "MatterAccess",
    "MatterLink",
    "MatterTransition",
    "MemoryChunk",
    "Obligation",
    "Organisation",
    "OrganisationSignatory",
    "OutboxEvent",
    "Playbook",
    "PlaybookVersion",
    "Product",
    "QualityChecklist",
    "QualityFinding",
    "QualitySample",
    "Request",
    "RequestDraft",
    "RequestType",
    "RetentionPolicy",
    "ReviewFinding",
    "SignatureRequest",
    "Template",
    "TemplateVersion",
    "User",
    "UserEntity",
    "Vendor",
]

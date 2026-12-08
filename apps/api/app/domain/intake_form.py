"""The guided intake form: what the portal asks, when it asks it, and what counts as an answer.

One definition serves both sides. The portal renders it and evaluates the same
conditions to decide what to show; the API evaluates them again on submission,
drops answers to questions that were not shown, and refuses anything missing or
malformed. Conditions are plain data for that reason: a rule written once in
Python and once in TypeScript would drift.

A condition is one of:

* ``{"field": name, "in": [values]}``: the answer is one of the values, or, for
  a multi-select, includes one of them.
* ``{"types": [codes]}``: the request type is one of these.
* ``{"not_types": [codes]}``: the request type is none of these.
* ``{"any": [conditions]}``: at least one holds.

A question shows when every condition in its ``show_when`` holds. A question
only ever depends on questions before it, so one pass in order settles them all.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

YES = "yes"
NO = "no"
UNKNOWN = "unknown"

YES_NO = [{"value": YES, "label": "Yes"}, {"value": NO, "label": "No"}]
YES_NO_UNKNOWN = [*YES_NO, {"value": UNKNOWN, "label": "I do not know"}]

TEXT_LIMIT = 255
LONG_TEXT_LIMIT = 4000
EMAIL_LIMIT = 320
AMOUNT_LIMIT = Decimal("1e13")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

NOT_AVAILABLE = {"value": "not_available", "label": "Not available"}
NOT_LISTED = {"value": "not_listed", "label": "Not found, enter the counterparty's name"}
CANNOT_FIND_AGREEMENT = {"value": "not_found", "label": "I can't find it"}
NOT_YET_KNOWN = {"value": "not_known", "label": "Not yet known"}

COUNTERPARTY_REVIEW = "counterparty_review"
FALLBACK_TYPE = "something_else"

#: The "How can Legal help you?" choices, in the order the portal lists them.
#: ``agreement_type`` is the route the platform proposes before reading any
#: answer; the requester never picks an agreement type themselves.
#: The organisation's agreement templates, by the name on the file. ``entity``
#: is set where a template belongs to one organisation only.
TEMPLATES: dict[str, dict] = {
    "bootcamp_sponsorship": {"name": "DSN Bootcamp Sponsorship Agreement", "entity": None},
    "content_consultancy": {
        "name": "DSN Content Development Consultancy Agreement",
        "entity": None,
    },
    "distributor": {"name": "DSN Distributor Agreement", "entity": None},
    "fixed_term_employment": {"name": "DSN Fixed-Term Employment Agreement", "entity": None},
    "mou": {"name": "DSN Memorandum of Understanding", "entity": None},
    "product_partnership": {"name": "DSN Product Partnership Agreement", "entity": None},
    "sla_dsn": {"name": "DSN Service Level Agreement", "entity": "DSN"},
    "volunteer": {"name": "DSN Volunteer Agreement (Project Support)", "entity": None},
    "sla_eai": {"name": "EqualyzAI Service Level Agreement", "entity": "EAI"},
    "nda_mutual": {"name": "Mutual Non-Disclosure Agreement", "entity": None},
    "nda_one_sided": {"name": "One-sided Non-Disclosure Agreement", "entity": None},
    "sub_grant": {"name": "Sub-Grant Agreement", "entity": None},
    "technical_consultancy": {
        "name": "Technical Individual Consultancy Agreement",
        "entity": None,
    },
}

#: Which templates each request type can lead to. An empty list means there is
#: no standard template and Legal decides.
TYPE_TEMPLATES: dict[str, list[str]] = {
    "engage_consultant": ["technical_consultancy", "content_consultancy"],
    "buy_goods_services": ["sla_dsn", "sla_eai"],
    "provide_services": ["sla_dsn", "sla_eai"],
    "work_with_partner": ["product_partnership", "distributor"],
    "share_confidential": ["nda_mutual", "nda_one_sided"],
    "personal_data": [],
    "funding": ["sub_grant", "bootcamp_sponsorship"],
    "research_collaboration": [],
    "memorandum_of_understanding": ["mou"],
    "counterparty_review": [],
    "change_existing": [],
    "something_else": ["volunteer", "fixed_term_employment"],
}

#: Shown under a request type when it has no template of its own.
NO_TEMPLATE_NOTE = {
    "personal_data": "Data Sharing or Data Processing Agreement",
    "research_collaboration": "Research or Collaboration Agreement",
    "counterparty_review": "The counterparty's own agreement",
    "change_existing": "The existing agreement",
}


def templates_for(type_code: str, entity: str | None = None) -> list[str]:
    """Template names a request type can lead to, for one entity if given."""
    return [
        TEMPLATES[key]["name"]
        for key in TYPE_TEMPLATES.get(type_code, [])
        if entity is None or TEMPLATES[key]["entity"] in (None, entity)
    ]


def template_line(type_code: str, entity: str | None = None) -> str:
    """What a request type card shows under its label: the template names."""
    names = templates_for(type_code, entity)
    return ", ".join(names) or NO_TEMPLATE_NOTE.get(type_code, "")


REQUEST_TYPES: list[dict] = [
    {
        "code": "engage_consultant",
        "business_label": "We want to engage a consultant",
        "agreement_type": "consultancy_agreement",
    },
    {
        "code": "buy_goods_services",
        "business_label": "We are buying goods or services",
        "agreement_type": "vendor_supplier_agreement",
    },
    {
        "code": "provide_services",
        "business_label": "We will provide services for another organisation",
        "agreement_type": "service_agreement",
    },
    {
        "code": "work_with_partner",
        "business_label": "We want to work with a partner",
        "agreement_type": "partnership_agreement",
    },
    {
        "code": "share_confidential",
        "business_label": "We want to share confidential information",
        "agreement_type": "nda_mutual",
        "tier_1_auto_issue": True,
    },
    {
        "code": "personal_data",
        "business_label": "We will share or process personal data",
        "agreement_type": "data_sharing_agreement",
    },
    {
        "code": "funding",
        "business_label": "We are providing or receiving funding",
        "agreement_type": "grant_agreement",
    },
    {
        "code": "research_collaboration",
        "business_label": "We are collaborating on research",
        "agreement_type": "research_collaboration_agreement",
    },
    {
        "code": "memorandum_of_understanding",
        "business_label": "We need a memorandum of understanding",
        "agreement_type": "memorandum_of_understanding",
    },
    {
        "code": COUNTERPARTY_REVIEW,
        "business_label": "A counterparty has sent us an agreement to review",
        "agreement_type": "other",
    },
    {
        "code": "change_existing",
        "business_label": "We need to amend, renew or terminate an existing agreement",
        "agreement_type": "other",
    },
    {
        "code": FALLBACK_TYPE,
        "business_label": "We need something else",
        "agreement_type": "other",
    },
]

_SETTINGS = {
    "engage_consultant": {"practice_code": "EMP"},
    "share_confidential": {"sla_hours": 8},
    "personal_data": {"practice_code": "DPR", "sla_hours": 72},
    COUNTERPARTY_REVIEW: {"sla_hours": 72, "drafting_enabled": False},
    "change_existing": {"drafting_enabled": False},
    FALLBACK_TYPE: {"drafting_enabled": False},
}


def request_type_rows() -> list[dict]:
    """The request types as rows, with the settings the Head of Legal can later change."""
    rows = []
    for order, entry in enumerate(REQUEST_TYPES, start=1):
        row = {
            "practice_code": "COM",
            "sla_hours": 48,
            "value_threshold": 5_000_000,
            "drafting_enabled": True,
            "tier_1_auto_issue": False,
            "fields": [],
            "mandatory_fields": [],
            "active": True,
            "sort_order": order,
            **entry,
            "description": template_line(entry["code"]),
            **_SETTINGS.get(entry["code"], {}),
        }
        rows.append(row)
    return rows


TYPE_CODES = frozenset(entry["code"] for entry in REQUEST_TYPES)

#: Where service levels, performance standards and expected outcomes are asked.
SERVICE_TYPES = [
    "engage_consultant",
    "buy_goods_services",
    "provide_services",
    "work_with_partner",
    "research_collaboration",
    "change_existing",
]
PROCUREMENT_TYPES = ["buy_goods_services"]
PAID = [
    "one_payment",
    "instalments",
    "milestones",
    "recurring",
    "reimbursement",
    UNKNOWN,
]

SECTIONS: list[dict] = [
    {"key": "about", "title": "About your request", "intent": "Who is asking, and by when."},
    {"key": "counterparty", "title": "Counterparty details", "intent": "Who the other side is."},
    {"key": "project", "title": "Project or engagement", "intent": "What the arrangement is for."},
    {"key": "dates", "title": "Dates and duration", "intent": "When it starts and how long."},
    {"key": "commercial", "title": "Contract value and payment", "intent": "Money, if any."},
    {"key": "data", "title": "Confidential information and personal data", "intent": ""},
    {"key": "ip", "title": "Intellectual property and publicity", "intent": ""},
    {"key": "people", "title": "Signatories and internal ownership", "intent": ""},
    {"key": "documents", "title": "Supporting documents", "intent": "What Legal should read."},
]


def _q(name: str, label: str, kind: str, section: str, **extra) -> dict:
    question = {"name": name, "label": label, "type": kind, "section": section}
    question["required"] = extra.pop("required", True)
    question.update(extra)
    return question


def _when(field: str, *values: str) -> dict:
    return {"field": field, "in": list(values)}


def _types(*codes: str) -> dict:
    return {"types": list(codes)}


QUESTIONS: list[dict] = [
    _q("department", "Your department", "text", "about"),
    _q(
        "legal_completion_date",
        "When do you need Legal to complete this?",
        "date",
        "about",
        min="today",
    ),
    _q("urgent", "Is this request urgent?", "choice", "about", options=YES_NO),
    _q(
        "urgency_reason",
        "Why is it urgent?",
        "textarea",
        "about",
        show_when=[_when("urgent", YES)],
        help_text="Legal uses this to decide whether to move it ahead of other work.",
    ),
    _q(
        "counterparty_deadline_given",
        "Has the counterparty given a deadline?",
        "choice",
        "about",
        options=YES_NO,
    ),
    _q(
        "counterparty_deadline",
        "What is the counterparty's deadline?",
        "date",
        "about",
        min="today",
        show_when=[_when("counterparty_deadline_given", YES)],
    ),
    _q(
        "change_action",
        "What needs to happen to the agreement?",
        "choice",
        "about",
        options=[
            {"value": "amend", "label": "Amend it"},
            {"value": "renew", "label": "Renew it"},
            {"value": "terminate", "label": "Terminate it"},
        ],
        show_when=[_types("change_existing")],
    ),
    _q(
        "existing_contract",
        "Which agreement is it?",
        "agreement",
        "about",
        unavailable=CANNOT_FIND_AGREEMENT,
        default=CANNOT_FIND_AGREEMENT["value"],
        show_when=[_types("change_existing")],
        help_text="Search your organisation's signed agreements by name or reference.",
    ),
    _q(
        "existing_agreement",
        "Describe the agreement",
        "text",
        "about",
        show_when=[_when("existing_contract", CANNOT_FIND_AGREEMENT["value"])],
        help_text="Its title, reference or date of signature, as far as you know them.",
    ),
    _q(
        "consultancy_kind",
        "What will the consultant do?",
        "choice",
        "about",
        options=[
            {"value": "technical", "label": "Technical work as an individual"},
            {"value": "content", "label": "Develop content, such as training materials"},
            {"value": UNKNOWN, "label": "Something else, or I do not know"},
        ],
        show_when=[_types("engage_consultant")],
    ),
    _q(
        "nda_direction",
        "Who will share confidential information?",
        "choice",
        "about",
        options=[
            {"value": "both", "label": "Both sides"},
            {"value": "one_side", "label": "Only one side"},
            {"value": UNKNOWN, "label": "I do not know"},
        ],
        show_when=[_types("share_confidential")],
    ),
    _q(
        "partnership_kind",
        "What kind of partnership is it?",
        "choice",
        "about",
        options=[
            {"value": "product", "label": "Building or offering a product together"},
            {"value": "distribution", "label": "They will distribute or resell our product"},
            {"value": UNKNOWN, "label": "Something else, or I do not know"},
        ],
        show_when=[_types("work_with_partner")],
    ),
    _q(
        "funding_kind",
        "What kind of funding is it?",
        "choice",
        "about",
        options=[
            {"value": "sub_grant", "label": "We are passing on part of a grant"},
            {"value": "sponsorship", "label": "A sponsor is funding a bootcamp or programme"},
            {"value": UNKNOWN, "label": "Something else, or I do not know"},
        ],
        show_when=[_types("funding")],
    ),
    _q(
        "existing_counterparty",
        "Counterparty",
        "counterparty",
        "counterparty",
        unavailable=NOT_LISTED,
        default=NOT_LISTED["value"],
        help_text="Search the organisations your entity has worked with. If they are not "
        "listed, keep the first option and type their full legal name.",
    ),
    _q(
        "counterparty_legal_name",
        "Counterparty's full legal name",
        "text",
        "counterparty",
        show_when=[_when("existing_counterparty", NOT_LISTED["value"])],
    ),
    _q(
        "worked_before",
        "Has DSN or EqualyzAI worked with this counterparty before?",
        "choice",
        "counterparty",
        options=YES_NO_UNKNOWN,
        show_when=[_when("existing_counterparty", NOT_LISTED["value"])],
    ),
    _q(
        "counterparty_kind",
        "Is the counterparty an individual or an organisation?",
        "choice",
        "counterparty",
        options=[
            {"value": "individual", "label": "An individual"},
            {"value": "organisation", "label": "An organisation"},
        ],
    ),
    _q(
        "counterparty_registration",
        "Registration number",
        "text",
        "counterparty",
        show_when=[_when("counterparty_kind", "organisation")],
        unavailable=NOT_AVAILABLE,
        help_text="RC number or the equivalent where they are registered.",
    ),
    _q(
        "registered_address",
        "Registered address",
        "textarea",
        "counterparty",
        show_when=[_when("counterparty_kind", "organisation")],
    ),
    _q(
        "contact_address",
        "Residential or contact address",
        "textarea",
        "counterparty",
        show_when=[_when("counterparty_kind", "individual")],
    ),
    _q("counterparty_contact_name", "Counterparty contact person", "text", "counterparty"),
    _q("counterparty_contact_email", "Contact person's email address", "email", "counterparty"),
    _q(
        "draft_provided",
        "Has the counterparty already provided a draft agreement?",
        "choice",
        "counterparty",
        options=YES_NO,
        show_when=[{"not_types": [COUNTERPARTY_REVIEW]}],
    ),
    _q(
        "counterparty_draft",
        "Upload the counterparty's draft",
        "file",
        "counterparty",
        show_when=[{"any": [_when("draft_provided", YES), _types(COUNTERPARTY_REVIEW)]}],
    ),
    _q("project_name", "Project or engagement name", "text", "project"),
    _q("agreement_purpose", "What is the purpose of the agreement?", "textarea", "project"),
    _q(
        "work_description",
        "Describe the work, services or deliverables involved",
        "textarea",
        "project",
    ),
    _q(
        "our_responsibilities",
        "What will DSN or EqualyzAI be responsible for?",
        "textarea",
        "project",
    ),
    _q(
        "counterparty_responsibilities",
        "What will the counterparty be responsible for?",
        "textarea",
        "project",
    ),
    _q("work_location", "Where will the work or services be performed?", "text", "project"),
    _q(
        "subcontractors",
        "Will the counterparty use subcontractors or other third parties?",
        "choice",
        "project",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "already_agreed",
        "Has anything already been agreed with the counterparty?",
        "choice",
        "project",
        options=YES_NO,
    ),
    _q(
        "already_agreed_detail",
        "What has been agreed?",
        "textarea",
        "project",
        show_when=[_when("already_agreed", YES)],
    ),
    _q(
        "exclusive",
        "Has exclusivity been discussed?",
        "choice",
        "project",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "exclusivity_detail",
        "Describe what has been discussed about exclusivity",
        "textarea",
        "project",
        show_when=[_when("exclusive", YES)],
        help_text="Legal will decide the clause. Tell us what was said.",
    ),
    _q(
        "brand_use",
        "Will either party use the other party's name, logo or brand publicly?",
        "choice",
        "project",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "service_levels",
        "Are there service levels, performance standards or expected outcomes?",
        "choice",
        "project",
        options=YES_NO_UNKNOWN,
        show_when=[_types(*SERVICE_TYPES)],
    ),
    _q(
        "service_levels_detail",
        "Describe them",
        "textarea",
        "project",
        show_when=[_types(*SERVICE_TYPES), _when("service_levels", YES)],
    ),
    _q("start_date", "Proposed start date", "date", "dates"),
    _q("end_date", "Proposed end date", "date", "dates", required=False, after="start_date"),
    _q(
        "milestones",
        "Important delivery dates or milestones",
        "textarea",
        "dates",
        required=False,
    ),
    _q(
        "renewal_discussed",
        "Has a renewal arrangement been discussed?",
        "choice",
        "dates",
        options=YES_NO,
    ),
    _q(
        "renewal_mode",
        "How would it renew?",
        "choice",
        "dates",
        options=[
            {"value": "automatic", "label": "Automatically"},
            {"value": "written", "label": "Only by written agreement"},
        ],
        show_when=[_when("renewal_discussed", YES)],
    ),
    _q(
        "renewal_period",
        "Proposed renewal period",
        "text",
        "dates",
        show_when=[_when("renewal_discussed", YES)],
    ),
    _q(
        "renewal_notice",
        "Notice required to prevent renewal",
        "text",
        "dates",
        required=False,
        show_when=[_when("renewal_discussed", YES)],
    ),
    _q(
        "payment_method",
        "How will payment be made?",
        "choice",
        "commercial",
        options=[
            {"value": "one_payment", "label": "One payment"},
            {"value": "instalments", "label": "Instalments"},
            {"value": "milestones", "label": "Milestone payments"},
            {"value": "recurring", "label": "Recurring payments"},
            {"value": "reimbursement", "label": "Reimbursement of approved expenses"},
            {"value": "no_payment", "label": "No payment"},
            {"value": UNKNOWN, "label": "I do not know"},
        ],
    ),
    _q(
        "contract_value",
        "Contract value",
        "number",
        "commercial",
        show_when=[_when("payment_method", *PAID)],
        unavailable=NOT_YET_KNOWN,
    ),
    _q(
        "contract_currency",
        "Currency",
        "choice",
        "commercial",
        options=[
            {"value": "NGN", "label": "Naira (NGN)"},
            {"value": "USD", "label": "US dollar (USD)"},
            {"value": "GBP", "label": "Pound sterling (GBP)"},
            {"value": "EUR", "label": "Euro (EUR)"},
        ],
        show_when=[_when("payment_method", *PAID)],
    ),
    _q(
        "tax_treatment",
        "Is the amount inclusive or exclusive of applicable taxes?",
        "choice",
        "commercial",
        options=[
            {"value": "inclusive", "label": "Inclusive"},
            {"value": "exclusive", "label": "Exclusive"},
            {"value": UNKNOWN, "label": "I do not know"},
        ],
        show_when=[_when("payment_method", *PAID)],
    ),
    _q(
        "payment_schedule",
        "Payment amounts and due dates",
        "textarea",
        "commercial",
        required=False,
        show_when=[_when("payment_method", *PAID)],
    ),
    _q(
        "payment_on_acceptance",
        "Will payment depend on acceptance of a deliverable or milestone?",
        "choice",
        "commercial",
        options=YES_NO_UNKNOWN,
        show_when=[_when("payment_method", *PAID)],
    ),
    _q(
        "finance_budget",
        "Has Finance confirmed the budget?",
        "choice",
        "commercial",
        options=[*YES_NO, {"value": "not_yet", "label": "Not yet"}],
        show_when=[_when("payment_method", *PAID)],
    ),
    _q(
        "completion_confirmer",
        "Who is responsible for confirming that the work has been completed?",
        "text",
        "commercial",
    ),
    _q(
        "purchase_order",
        "Is a purchase order required?",
        "choice",
        "commercial",
        options=YES_NO_UNKNOWN,
        show_when=[_types(*PROCUREMENT_TYPES)],
    ),
    _q(
        "confidential_info",
        "Will either party share information that is confidential or not publicly available?",
        "choice",
        "data",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "confidential_direction",
        "Who will share confidential information?",
        "choice",
        "data",
        options=[
            {"value": "us", "label": "We will share ours"},
            {"value": "them", "label": "They will share theirs"},
            {"value": "both", "label": "Both sides"},
        ],
        show_when=[_when("confidential_info", YES), {"not_types": ["share_confidential"]}],
    ),
    _q(
        "personal_data_access",
        "Will the counterparty collect, receive, store, view or otherwise access "
        "information about identifiable people?",
        "choice",
        "data",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "data_types",
        "What type of information will be involved?",
        "multi",
        "data",
        options=[
            {"value": "contact", "label": "Names and contact details"},
            {"value": "staff", "label": "Employee or consultant information"},
            {"value": "participants", "label": "Participant or learner information"},
            {"value": "financial", "label": "Financial information"},
            {"value": "identification", "label": "Identification documents"},
            {"value": "health", "label": "Health information"},
            {"value": "biometric", "label": "Biometric, voice or image data"},
            {"value": "children", "label": "Children's information"},
            {"value": "other", "label": "Other information"},
            {"value": UNKNOWN, "label": "I do not know"},
        ],
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "data_types_other",
        "What other information?",
        "text",
        "data",
        show_when=[_when("personal_data_access", YES), _when("data_types", "other")],
    ),
    _q(
        "data_subjects",
        "Whose information will be involved?",
        "textarea",
        "data",
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "data_need",
        "Why does the counterparty need the information?",
        "textarea",
        "data",
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "outside_nigeria",
        "Will the information be stored or accessed outside Nigeria?",
        "choice",
        "data",
        options=YES_NO_UNKNOWN,
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "data_third_parties",
        "Will another service provider or subcontractor have access to the information?",
        "choice",
        "data",
        options=YES_NO_UNKNOWN,
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "ai_processing",
        "Will the information be processed by AI or automated decision tools?",
        "choice",
        "data",
        options=YES_NO_UNKNOWN,
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "data_hosting",
        "Where will it be stored or hosted?",
        "text",
        "data",
        required=False,
        help_text="For example the country, the cloud provider or the system, as far as you know.",
        show_when=[_when("personal_data_access", YES)],
    ),
    _q(
        "creates_work",
        "Will either party create content, software, designs, training materials, reports, "
        "data, models or other work under the arrangement?",
        "choice",
        "ip",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "created_work",
        "What will be created?",
        "textarea",
        "ip",
        show_when=[_when("creates_work", YES)],
    ),
    _q(
        "ownership_discussed",
        "Has ownership of the new work been discussed?",
        "choice",
        "ip",
        options=YES_NO,
        show_when=[_when("creates_work", YES)],
    ),
    _q(
        "ownership_detail",
        "What was discussed about ownership?",
        "textarea",
        "ip",
        show_when=[_when("creates_work", YES), _when("ownership_discussed", YES)],
    ),
    _q(
        "existing_materials",
        "Will either party use materials, software, data, content, tools or intellectual "
        "property that already exists?",
        "choice",
        "ip",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "existing_owner",
        "Who currently owns those existing materials?",
        "text",
        "ip",
        show_when=[_when("existing_materials", YES)],
    ),
    _q(
        "permission_needed",
        "Will either party need permission to use, modify, reproduce or distribute them?",
        "choice",
        "ip",
        options=YES_NO_UNKNOWN,
        show_when=[_when("existing_materials", YES)],
    ),
    _q(
        "publicity",
        "Will either party publish, promote or make a public announcement about the arrangement?",
        "choice",
        "ip",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "likeness",
        "Will photographs, videos, recordings, voices or likenesses be created or used?",
        "choice",
        "ip",
        options=YES_NO_UNKNOWN,
    ),
    _q(
        "internal_owner",
        "Who is the internal owner responsible for the arrangement?",
        "text",
        "people",
    ),
    _q(
        "clarification_contact",
        "Who should the Legal team contact if clarification is required?",
        "text",
        "people",
    ),
    _q(
        "counterparty_main_contact",
        "Who is the counterparty's main contact person?",
        "text",
        "people",
    ),
    _q(
        "proposed_our_signatory",
        "Proposed DSN or EqualyzAI signatory",
        "text",
        "people",
        required=False,
        help_text="If known. The platform confirms the final signatory from the authority rules.",
    ),
    _q(
        "proposed_counterparty_signatory",
        "Proposed counterparty signatory",
        "text",
        "people",
        required=False,
        help_text="If known.",
    ),
    _q(
        "supporting_documents",
        "Supporting documents",
        "file",
        "documents",
        required_unless_file="counterparty_draft",
        help_text=(
            "Attach what is relevant: proposal, quotation, scope of work, term sheet, "
            "project brief, purchase order, budget approval, an email confirming agreed "
            "commercial terms, data specification, delivery or payment schedule, or the "
            "earlier agreement being amended, renewed or replaced."
        ),
    ),
]

QUESTION_BY_NAME = {question["name"]: question for question in QUESTIONS}
FILE_FIELDS = frozenset(q["name"] for q in QUESTIONS if q["type"] == "file")
SPECIAL_CATEGORY_DATA = frozenset({"health", "biometric", "children"})

_YES_OR_UNKNOWN_REASONS = (
    ("personal_data_access", "Personal information involved", "Uncertain: personal information"),
    ("confidential_info", "Confidential information shared", "Uncertain: confidential information"),
    ("outside_nigeria", "Leaves Nigeria", "Uncertain: leaves Nigeria"),
    (
        "data_third_parties",
        "Service provider or subcontractor access",
        "Uncertain: service provider or subcontractor access",
    ),
    ("ai_processing", "AI or automated decision tools", "Uncertain: AI or automated decisions"),
)


def privacy_reasons(answers: dict, type_code: str) -> list[str]:
    """Plain labels for why a request needs privacy or confidentiality review.

    An answer of "I do not know" counts as a reason, never as a No: the person
    asking could not rule the risk out, so Legal has to.
    """
    reasons: list[str] = []
    for name, if_yes, if_unknown in _YES_OR_UNKNOWN_REASONS:
        if not shown(QUESTION_BY_NAME[name], answers, type_code):
            continue
        if answers.get(name) == YES:
            reasons.append(if_yes)
        elif answers.get(name) == UNKNOWN:
            reasons.append(if_unknown)
    if shown(QUESTION_BY_NAME["data_types"], answers, type_code):
        chosen = answers.get("data_types") or []
        labels = {o["value"]: o["label"] for o in QUESTION_BY_NAME["data_types"]["options"]}
        reasons.extend(labels[kind] for kind in sorted(SPECIAL_CATEGORY_DATA) if kind in chosen)
        if UNKNOWN in chosen:
            reasons.append("Uncertain: type of information")
    return reasons


def definition() -> dict:
    return {
        "sections": SECTIONS,
        "questions": QUESTIONS,
        "template_lines": {
            code: {entity: template_line(code, entity) for entity in ("DSN", "EAI")}
            for code in TYPE_TEMPLATES
        },
        "limits": {"text": TEXT_LIMIT, "textarea": LONG_TEXT_LIMIT, "email": EMAIL_LIMIT},
    }


def holds(condition: dict, answers: dict, type_code: str) -> bool:
    if "any" in condition:
        return any(holds(part, answers, type_code) for part in condition["any"])
    if "types" in condition:
        return type_code in condition["types"]
    if "not_types" in condition:
        return type_code not in condition["not_types"]
    value = answers.get(condition["field"])
    if isinstance(value, list):
        return any(item in condition["in"] for item in value)
    return value in condition["in"]


def shown(question: dict, answers: dict, type_code: str) -> bool:
    return all(holds(c, answers, type_code) for c in question.get("show_when", []))


def _blank(value: object) -> bool:
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def amount_problem(value: object) -> str | None:
    """Why a number cannot be accepted, or None when it can.

    The column is Numeric(18, 2), so sixteen digits before the point fit;
    thirteen keeps clear of the limit with room for two decimals.
    """
    if isinstance(value, bool):
        return "must be a number."
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        return "must be a number."
    if not amount.is_finite():
        return "must be a number."
    if amount < 0:
        return "cannot be negative."
    if amount >= AMOUNT_LIMIT:
        return "is too large. Use at most thirteen digits before the decimal point."
    if amount.as_tuple().exponent < -2:
        return "can have at most two decimal places."
    return None


def _as_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _value_problem(question: dict, value: object, clean: dict, today: date) -> str | None:
    kind = question["type"]
    unavailable = question.get("unavailable")
    if unavailable and value == unavailable["value"]:
        return None
    if kind in ("choice", "multi"):
        allowed = {option["value"] for option in question["options"]}
        items = value if kind == "multi" else [value]
        if not isinstance(items, list) or any(item not in allowed for item in items):
            return "Choose one of the options given."
        if kind == "multi" and len(set(items)) != len(items):
            return "Each option can be chosen once."
        return None
    if not isinstance(value, str):
        return "This answer is not in a form the platform can read."
    text = value.strip()
    if kind == "text" and len(text) > TEXT_LIMIT:
        return f"Use at most {TEXT_LIMIT} characters."
    if kind == "textarea" and len(text) > LONG_TEXT_LIMIT:
        return f"Use at most {LONG_TEXT_LIMIT} characters."
    if kind == "email":
        if len(text) > EMAIL_LIMIT or not EMAIL_PATTERN.match(text):
            return "Enter an email address in the form name@example.com."
    if kind == "number":
        problem = amount_problem(text)
        return f"{question['label']} {problem}" if problem else None
    if kind == "date":
        parsed = _as_date(text)
        if parsed is None:
            return "Enter a date."
        if question.get("min") == "today" and parsed < today:
            return "This date cannot be in the past."
        earlier = _as_date(clean.get(question.get("after", ""), ""))
        if earlier and parsed < earlier:
            label = QUESTION_BY_NAME[question["after"]]["label"].lower()
            return f"This date cannot be before the {label}."
    return None


def validate(
    type_code: str,
    answers: dict,
    file_counts: dict[str, int],
    today: date,
) -> tuple[dict, dict[str, str]]:
    """The answers kept and every problem found, keyed by question name.

    Answers to questions that were not shown are dropped: a requester who said
    yes, typed a reason, then changed it to no has not given a reason. Names
    the form does not define are dropped for the same reason.
    """
    clean: dict = {}
    errors: dict[str, str] = {}
    for question in QUESTIONS:
        name = question["name"]
        if not shown(question, clean, type_code):
            continue
        if question["type"] == "file":
            needed = question["required"] and not file_counts.get(
                question.get("required_unless_file", ""), 0
            )
            if needed and not file_counts.get(name, 0):
                errors[name] = "Attach at least one document."
            continue
        value = answers.get(name)
        if _blank(value) and "default" in question:
            value = question["default"]
        if _blank(value):
            if question["required"]:
                errors[name] = "This question needs an answer."
            continue
        problem = _value_problem(question, value, clean, today)
        if problem:
            errors[name] = problem
            continue
        clean[name] = value.strip() if isinstance(value, str) else value
    for name in FILE_FIELDS:
        if file_counts.get(name) and not shown(QUESTION_BY_NAME[name], clean, type_code):
            errors[name] = "This upload is not part of the request as answered."
    return clean, errors


def readable(question: dict, value: object) -> str:
    unavailable = question.get("unavailable")
    if unavailable and value == unavailable["value"]:
        return unavailable["label"]
    labels = {option["value"]: option["label"] for option in question.get("options", [])}
    if isinstance(value, list):
        return ", ".join(labels.get(item, str(item)) for item in value)
    if question["type"] == "number" and amount_problem(value) is None:
        return f"{Decimal(str(value)):,}"
    if question["type"] == "date" and _as_date(value):
        return _as_date(value).strftime("%-d %b %Y")
    return labels.get(value, str(value)) if labels else str(value)


_TEMPLATE_BY_ANSWER = {
    ("consultancy_kind", "technical"): "technical_consultancy",
    ("consultancy_kind", "content"): "content_consultancy",
    ("nda_direction", "both"): "nda_mutual",
    ("nda_direction", "one_side"): "nda_one_sided",
    ("partnership_kind", "product"): "product_partnership",
    ("partnership_kind", "distribution"): "distributor",
    ("funding_kind", "sub_grant"): "sub_grant",
    ("funding_kind", "sponsorship"): "bootcamp_sponsorship",
}


def _proposed_template(type_code: str, entity: str, answers: dict) -> str | None:
    for (field, value), key in _TEMPLATE_BY_ANSWER.items():
        if answers.get(field) == value and key in TYPE_TEMPLATES.get(type_code, []):
            return TEMPLATES[key]["name"]
    candidates = templates_for(type_code, entity)
    return candidates[0] if len(candidates) == 1 else None


def propose_route(type_code: str, default_agreement: str, answers: dict, entity: str) -> dict:
    """The route the platform suggests to Legal. Legal decides; this is a starting point.

    The request type sets the agreement, then the answers add what else the
    matter needs. A non-Legal requester is never asked to classify anything.
    """
    from app.domain.agreements import AGREEMENT_TYPES

    agreement = default_agreement
    reasons = [f"Request type: {_label_of(type_code)}."]
    also: list[str] = []

    if type_code == COUNTERPARTY_REVIEW:
        reasons.append("The counterparty supplied the paper, so this is a review of their draft.")
    elif answers.get("draft_provided") == YES:
        reasons.append("A counterparty draft was provided; review it before drafting our own.")
    if type_code == "change_existing" and answers.get("change_action"):
        action = readable(QUESTION_BY_NAME["change_action"], answers["change_action"])
        reasons.append(f"Action requested: {action}.")

    if answers.get("personal_data_access") == YES and agreement != "data_sharing_agreement":
        also.append("data_sharing_agreement")
        reasons.append("Personal data is involved, so data protection terms are needed.")
    if answers.get("outside_nigeria") == YES:
        reasons.append("Information leaves Nigeria; a transfer assessment is needed.")
    if answers.get("confidential_info") == YES and agreement not in ("nda_mutual", "nda_one_sided"):
        reasons.append("Confidential information is shared; confirm confidentiality terms.")
    if YES in (answers.get("creates_work"), answers.get("likeness"), answers.get("brand_use")):
        also.append("content_media_ip")
        reasons.append("New work, likenesses or brand use are involved; settle IP and publicity.")
    if answers.get("exclusive") == YES:
        reasons.append("Exclusivity has been discussed; Legal to decide the clause.")

    template = _proposed_template(type_code, entity, answers)
    if template:
        reasons.append(f"Proposed template: {template}.")
    elif templates_for(type_code, entity):
        reasons.append("More than one template fits; Legal to choose.")
    else:
        reasons.append("There is no standard template; Legal to choose the paper.")

    return {
        "template": template,
        "template_candidates": templates_for(type_code, entity),
        "agreement_type": agreement,
        "agreement_label": AGREEMENT_TYPES.get(agreement, agreement),
        "also_consider": [
            {"agreement_type": code, "label": AGREEMENT_TYPES.get(code, code)} for code in also
        ],
        "reasons": reasons,
    }


def _label_of(type_code: str) -> str:
    for entry in REQUEST_TYPES:
        if entry["code"] == type_code:
            return entry["business_label"]
    return type_code


def answer_sections(type_code: str, answers: dict) -> list[dict]:
    """Answers grouped under the section and question the requester saw.

    Numbered the way the form numbered them: sections and questions count only
    when shown, so 2.3 here is 2.3 on the requester's screen. An optional
    question left blank reads "Not answered"; files are listed separately.
    """
    numbered = []
    for section in SECTIONS:
        questions = [
            q for q in QUESTIONS if q["section"] == section["key"] and shown(q, answers, type_code)
        ]
        if not questions:
            continue
        position = len(numbered) + 1
        rows = [
            {
                "number": f"{position}.{index}",
                "name": question["name"],
                "label": question["label"],
                "value": "Not answered"
                if _blank(answers.get(question["name"]))
                else readable(question, answers[question["name"]]),
            }
            for index, question in enumerate(questions, start=1)
            if question["type"] != "file"
        ]
        numbered.append(
            {
                "key": section["key"],
                "number": str(position),
                "title": section["title"],
                "answers": rows,
            }
        )
    return [section for section in numbered if section["answers"]]

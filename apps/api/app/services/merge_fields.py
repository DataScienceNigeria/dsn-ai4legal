"""Values for a template's placeholders, and where each one came from.

The field dictionary says which record a value belongs to. This reads those
records for a matter: the contracting entity, the counterparty, the request's
intake answers and the matter itself. Legal can overwrite any value when
generating; ``apply`` records that the value then came from Legal, and the
derived values, such as an amount in words, are worked out from whatever value
was finally used.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain import template_fields

UNANSWERED = {"", "not_known", "not_available", "unknown"}

INTAKE: dict[str, str] = {
    "project_name": "project_name",
    "start_date": "start_date",
    "project_start_date": "start_date",
    "employment_start_date": "start_date",
    "end_date": "end_date",
    "project_end_date": "end_date",
    "employment_end_date": "end_date",
    "scope_of_work": "work_description",
    "project_scope": "work_description",
    "entity_obligations": "our_responsibilities",
    "counterparty_obligations": "counterparty_responsibilities",
    "work_location": "work_location",
    "service_levels": "service_levels_detail",
    "milestones": "milestones",
    "project_milestones": "milestones",
    "payment_schedule": "payment_schedule",
    "purpose": "agreement_purpose",
    "nda_purpose": "agreement_purpose",
    "project_purpose": "agreement_purpose",
    "counterparty_notice_contact": "counterparty_contact_name",
    "counterparty_notice_attention": "counterparty_contact_name",
    "counterparty_notice_email": "counterparty_contact_email",
    "employee_email": "counterparty_contact_email",
    "employee_notice_email": "counterparty_contact_email",
    "counterparty_signatory_name": "proposed_counterparty_signatory",
    "currency": "contract_currency",
    "contract_value": "contract_value",
    "contract_amount": "contract_value",
}

IN_WORDS: dict[str, str] = {
    "contract_value_in_words": "contract_value",
    "contract_amount_in_words": "contract_amount",
    "grant_amount_in_words": "grant_amount",
    "sponsorship_amount_in_words": "sponsorship_amount",
    "total_project_budget_in_words": "total_project_budget",
    "salary_in_words": "monthly_salary",
}

CURRENCY_WORDS: dict[str, tuple[str, str]] = {
    "NGN": ("Naira", "Kobo"),
    "USD": ("United States Dollars", "Cents"),
    "GBP": ("Pounds Sterling", "Pence"),
    "EUR": ("Euros", "Cents"),
}


def collect(
    *,
    matter,
    organisation,
    counterparty,
    answers: dict | None,
    today: date,
    address_of,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Every dictionary value the records hold, with the source of each."""
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}

    def put(name: str, value: Any, source: str) -> None:
        if name in values or value is None:
            return
        if isinstance(value, str) and value.strip().lower() in UNANSWERED:
            return
        values[name] = value.strip() if isinstance(value, str) else value
        sources[name] = source

    if organisation is not None:
        for name, value in (
            ("entity_name", organisation.legal_name),
            ("entity_short_name", organisation.trading_name or organisation.legal_name),
            ("entity_address", organisation.registered_address),
            ("entity_notice_address", organisation.registered_address),
            ("entity_registration_number", organisation.registration_number),
            ("entity_jurisdiction", organisation.default_jurisdiction),
            ("entity_notice_email", organisation.contact_email),
            ("entity_notice_phone", organisation.contact_phone),
            ("entity_signatory_name", organisation.signatory_name),
            ("entity_signatory_title", organisation.signatory_title),
            ("entity_signatory_designation", organisation.signatory_title),
        ):
            put(name, value, "organisation")

    if counterparty is not None:
        address = address_of(counterparty.addresses)
        for name in ("counterparty_name", "consultant_name", "employee_name"):
            put(name, counterparty.legal_name, "counterparty")
        for name in (
            "counterparty_address",
            "counterparty_notice_address",
            "consultant_address",
            "employee_address",
            "employee_notice_address",
        ):
            put(name, address, "counterparty")
        put("counterparty_registration_number", counterparty.registration_number, "counterparty")
        put("counterparty_jurisdiction", counterparty.jurisdiction, "counterparty")
        put(
            "counterparty_short_name",
            (counterparty.trading_names or [None])[0],
            "counterparty",
        )

    answered = answers or {}
    for name, question in INTAKE.items():
        put(name, answered.get(question), "intake")
    put("entity_signatory_name", answered.get("proposed_our_signatory"), "intake")
    put("counterparty_registration_number", answered.get("counterparty_registration"), "intake")
    for name in ("counterparty_address", "counterparty_notice_address"):
        put(name, answered.get("registered_address") or answered.get("contact_address"), "intake")

    if matter is not None:
        put("currency", matter.value_currency, "matter")
        if matter.value_amount:
            put("contract_value", float(matter.value_amount), "matter")
            put("contract_amount", float(matter.value_amount), "matter")
    put("effective_date", today.isoformat(), "matter")
    put("letter_date", today.isoformat(), "matter")

    for field in template_fields.FIELDS.values():
        if field.source == "signing":
            put(field.name, template_fields.SIGNING_LINE, "signing")
    return values, sources


def apply(values: dict[str, Any], sources: dict[str, str], supplied: dict[str, Any]) -> None:
    """Legal's entries win, then derived values are worked out from the result."""
    for name, value in supplied.items():
        if value in (None, "") or (isinstance(value, str) and not value.strip()):
            continue
        values[name] = value.strip() if isinstance(value, str) else value
        sources[name] = "legal"

    jurisdiction = values.get("entity_jurisdiction")
    if "governing_law" not in supplied and jurisdiction:
        values["governing_law"] = governing_law(str(jurisdiction))
        sources["governing_law"] = "derived"
    for name, amount_field in IN_WORDS.items():
        if supplied.get(name):
            continue
        words = amount_in_words(values.get(amount_field), values.get("currency"))
        if words:
            values[name] = words
            sources[name] = "derived"
        else:
            values.pop(name, None)
            sources.pop(name, None)


def governing_law(jurisdiction: str) -> str:
    if jurisdiction.strip().lower() == "nigeria":
        return "the laws of the Federal Republic of Nigeria"
    return f"the laws of {jurisdiction.strip()}"


def parse_amount(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def amount_in_words(value: Any, currency: Any) -> str | None:
    amount = parse_amount(value)
    if amount is None:
        return None
    whole = int(amount)
    fraction = int((amount - whole) * 100)
    major, minor = CURRENCY_WORDS.get(str(currency or "").upper(), ("", "Cents"))
    words = f"{_words(whole)} {major}".strip()
    if fraction:
        words = f"{words} and {_words(fraction)} {minor}"
    return words


ONES = (
    "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen "
    "Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen"
).split()
TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
SCALES = ((10**12, "Trillion"), (10**9, "Billion"), (10**6, "Million"), (1000, "Thousand"))


def _words(number: int) -> str:
    if number < 20:
        return ONES[number]
    if number < 100:
        tens, rest = divmod(number, 10)
        return TENS[tens] + (f"-{ONES[rest]}" if rest else "")
    if number < 1000:
        hundreds, rest = divmod(number, 100)
        tail = f" and {_words(rest)}" if rest else ""
        return f"{ONES[hundreds]} Hundred{tail}"
    for scale, name in SCALES:
        if number >= scale:
            head, rest = divmod(number, scale)
            if not rest:
                return f"{_words(head)} {name}"
            joiner = " and " if rest < 100 else " "
            return f"{_words(head)} {name}{joiner}{_words(rest)}"
    return str(number)

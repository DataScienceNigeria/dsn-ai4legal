"""Dates, contract value and payment terms held on the matter.

The intake answers say what the requester told us. These fields say what Legal
is working to. They start as a copy of the answers at acceptance and are then
Legal's to correct; the answers themselves are never rewritten.

The same rules decide when Finance has to confirm the money, so the chain and
the matter page cannot disagree about why Finance is on it.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.domain import intake_form
from app.domain.agreements import INBOUND_FUNDING

CURRENCIES = ("NGN", "USD", "GBP", "EUR")
TAX_TREATMENTS = ("inclusive", "exclusive", "unknown")
PAYMENT_STRUCTURES = (
    "one_payment",
    "instalments",
    "milestones",
    "recurring",
    "reimbursement",
    "no_payment",
    "unknown",
)
YES_NO_UNKNOWN = ("yes", "no", "unknown")
BUDGET_STATUSES = ("yes", "no", "not_yet")
UNCONFIRMED_BUDGET = ("no", "not_yet")

TEXT_LIMIT = intake_form.LONG_TEXT_LIMIT
LABEL_LIMIT = intake_form.TEXT_LIMIT
MILESTONE_LIMIT = 50

DATE_FIELDS = ("requested_completion_date", "counterparty_deadline", "start_date", "end_date")
CHOICE_FIELDS = {
    "tax_treatment": TAX_TREATMENTS,
    "payment_structure": PAYMENT_STRUCTURES,
    "payment_on_acceptance": YES_NO_UNKNOWN,
    "finance_budget_status": BUDGET_STATUSES,
    "purchase_order_required": YES_NO_UNKNOWN,
    "value_currency": CURRENCIES,
}
TEXT_FIELDS = ("payment_schedule", "milestones_note")
FIELDS = (
    *DATE_FIELDS,
    *CHOICE_FIELDS,
    *TEXT_FIELDS,
    "value_amount",
    "milestones",
)

MONEY_IN_TYPES = frozenset({"provide_services"})
FUNDING_TYPES = frozenset({"funding"})

LABELS = {
    "requested_completion_date": "Requested Legal completion date",
    "counterparty_deadline": "Counterparty deadline",
    "start_date": "Start date",
    "end_date": "End date",
    "tax_treatment": "Tax treatment",
    "payment_structure": "Payment structure",
    "payment_on_acceptance": "Payment on acceptance",
    "finance_budget_status": "Finance budget confirmed",
    "purchase_order_required": "Purchase order required",
    "value_currency": "Currency",
    "value_amount": "Contract value",
    "payment_schedule": "Payment schedule",
    "milestones_note": "Milestones as described",
    "milestones": "Milestones",
}


def values_of(matter: object) -> dict:
    return {field: getattr(matter, field) for field in FIELDS}


def _date(value: object) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _choice(value: object, allowed: tuple[str, ...]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def from_answers(answers: dict | None) -> dict:
    """The structured fields a set of intake answers supports, and nothing more."""
    answers = answers or {}
    schedule = answers.get("payment_schedule")
    note = answers.get("milestones")
    return {
        "requested_completion_date": _date(answers.get("legal_completion_date")),
        "counterparty_deadline": _date(answers.get("counterparty_deadline"))
        if answers.get("counterparty_deadline_given") == intake_form.YES
        else None,
        "start_date": _date(answers.get("start_date")),
        "end_date": _date(answers.get("end_date")),
        "tax_treatment": _choice(answers.get("tax_treatment"), TAX_TREATMENTS),
        "payment_structure": _choice(answers.get("payment_method"), PAYMENT_STRUCTURES),
        "payment_schedule": _text(schedule),
        "milestones_note": _text(note),
        "payment_on_acceptance": _choice(answers.get("payment_on_acceptance"), YES_NO_UNKNOWN),
        "finance_budget_status": _choice(answers.get("finance_budget"), BUDGET_STATUSES),
        "purchase_order_required": _choice(answers.get("purchase_order"), YES_NO_UNKNOWN),
    }


ORDERED = frozenset({"start_date", "end_date", "milestones"})


def stored(values: dict) -> dict:
    """Values in a form JSON can hold: dates as ISO text, amounts as text."""
    out: dict = {}
    for field, value in values.items():
        if isinstance(value, date):
            out[field] = value.isoformat()
        elif isinstance(value, Decimal):
            out[field] = str(value)
        else:
            out[field] = value
    return out


def unstored(values: dict | None) -> dict:
    out: dict = {}
    for field, value in (values or {}).items():
        out[field] = _date(value) if field in DATE_FIELDS else value
    return out


def for_request(answers: dict | None, overrides: dict | None) -> dict:
    """What the matter will start from: the answers, then Legal's triage corrections."""
    return {**from_answers(answers), "milestones": [], **unstored(overrides)}


def _clean_amount(value: object, field: str, errors: dict) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    problem = intake_form.amount_problem(value)
    if problem:
        errors[field] = f"The amount {problem}"
        return None
    return Decimal(str(value).strip())


def _clean_milestones(raw: object, errors: dict) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors["milestones"] = "Milestones must be a list."
        return []
    if len(raw) > MILESTONE_LIMIT:
        errors["milestones"] = f"Record at most {MILESTONE_LIMIT} milestones."
        return []
    rows: list[dict] = []
    for index, item in enumerate(raw):
        key = f"milestones.{index}"
        if not isinstance(item, dict):
            errors[f"{key}.label"] = "Each milestone needs a label."
            continue
        rows.append(_clean_milestone(key, item, errors))
    return rows


def _clean_milestone(key: str, item: dict, errors: dict) -> dict:
    label = item.get("label")
    label = label.strip() if isinstance(label, str) else ""
    if not label:
        errors[f"{key}.label"] = "Give the milestone a label."
    elif len(label) > LABEL_LIMIT:
        errors[f"{key}.label"] = f"Keep the label to {LABEL_LIMIT} characters."
    parsed = _clean_date(f"{key}.date", item.get("date"), errors)
    amount = _clean_amount(item.get("amount"), f"{key}.amount", errors)
    return {
        "label": label,
        "date": parsed.isoformat() if parsed else None,
        "amount": str(amount) if amount is not None else None,
    }


def _clean_date(field: str, value: object, errors: dict) -> date | None:
    parsed = _date(value)
    if value and parsed is None:
        errors[field] = "Enter a real date."
    return parsed


def _clean_choice(field: str, value: object, errors: dict) -> str | None:
    if value in (None, "") and field != "value_currency":
        return None
    if value not in CHOICE_FIELDS[field]:
        errors[field] = "Choose one of the listed options."
        return None
    return value


def _clean_text(field: str, value: object, errors: dict) -> str | None:
    if value is not None and not isinstance(value, str):
        errors[field] = "Enter text."
        return None
    text = (value or "").strip()
    if len(text) > TEXT_LIMIT:
        errors[field] = f"Keep this to {TEXT_LIMIT} characters."
    return text or None


def _clean_field(field: str, value: object, errors: dict) -> object:
    if field in DATE_FIELDS:
        return _clean_date(field, value, errors)
    if field in CHOICE_FIELDS:
        return _clean_choice(field, value, errors)
    if field in TEXT_FIELDS:
        return _clean_text(field, value, errors)
    if field == "value_amount":
        return _clean_amount(value, field, errors)
    return _clean_milestones(value, errors)


def clean(changes: dict, current: dict) -> tuple[dict, dict]:
    """Normalise a partial edit and check it against the values it lands on.

    Returns the cleaned changes and the field errors. Date order is checked on
    the merged result, so moving only the end date still has to respect the
    start date already held.
    """
    errors: dict[str, str] = {}
    cleaned: dict = {}
    for field, value in changes.items():
        if field not in FIELDS:
            errors[field] = "This field cannot be edited here."
        else:
            cleaned[field] = _clean_field(field, value, errors)

    if ORDERED.intersection(changes):
        errors.update(order_problems({**current, **cleaned}))
    return cleaned, errors


def order_problems(values: dict) -> dict[str, str]:
    start, end = values.get("start_date"), values.get("end_date")
    problems: dict[str, str] = {}
    if start and end and end < start:
        problems["end_date"] = "The end date cannot be before the start date."
    for index, row in enumerate(values.get("milestones") or []):
        when = _date(row.get("date"))
        if when is None:
            continue
        if start and when < start:
            problems[f"milestones.{index}.date"] = "This milestone falls before the start date."
        elif end and when > end:
            problems[f"milestones.{index}.date"] = "This milestone falls after the end date."
    return problems


def _money(amount: Decimal, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def milestone_warnings(values: dict) -> list[str]:
    """Totals that do not match are worth a second look, never a refusal.

    Milestones are recorded in the contract currency, so the comparison is only
    made when a contract value is held and at least one milestone has an amount.
    """
    value = values.get("value_amount")
    rows = values.get("milestones") or []
    amounts = [Decimal(row["amount"]) for row in rows if row.get("amount")]
    if value is None or not amounts:
        return []
    total = sum(amounts, Decimal(0))
    value = Decimal(str(value))
    if total == value:
        return []
    currency = values.get("value_currency") or "NGN"
    return [
        f"The milestone amounts add up to {_money(total, currency)}, but the contract value "
        f"is {_money(value, currency)}."
    ]


def finance_reasons(
    values: dict, request_type_code: str | None, agreement_type: str | None
) -> list[str]:
    """Each reason Finance has to confirm the money, in plain words.

    Any one is enough. An empty list means nothing about the money needs
    Finance, which the chain records as a note instead of a step.
    """
    reasons: list[str] = []
    value = values.get("value_amount")
    currency = values.get("value_currency") or "NGN"
    if value is not None and Decimal(str(value)) > 0:
        reasons.append(f"The contract value is {_money(Decimal(str(value)), currency)}.")
    payment = values.get("payment_structure")
    if payment == "reimbursement":
        reasons.append("Payment is by reimbursement of approved expenses.")
    elif payment == "unknown":
        reasons.append("Nobody has said how payment will be made.")
    if currency != "NGN":
        reasons.append(f"The contract is in {currency}, not naira.")
    if request_type_code in FUNDING_TYPES:
        reasons.append("This is a funding arrangement.")
    elif agreement_type in INBOUND_FUNDING or (
        request_type_code in MONEY_IN_TYPES and payment != "no_payment"
    ):
        reasons.append("Money is received by DSN or EqualyzAI under this agreement.")
    if values.get("tax_treatment") == "unknown":
        reasons.append("Nobody has said whether the amount includes tax.")
    status = values.get("finance_budget_status")
    if status == "no":
        reasons.append("The Finance budget is recorded as not confirmed.")
    elif status == "not_yet":
        reasons.append("The Finance budget is recorded as not yet confirmed.")
    return reasons

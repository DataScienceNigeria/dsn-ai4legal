from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Milestone(BaseModel):
    label: str
    date: dt.date | None = None
    amount: str | None = None


class MatterTerms(BaseModel):
    requested_completion_date: dt.date | None = None
    counterparty_deadline: dt.date | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    value_amount: str | None = None
    value_currency: str = "NGN"
    tax_treatment: str | None = None
    payment_structure: str | None = None
    payment_schedule: str | None = None
    milestones_note: str | None = None
    payment_on_acceptance: str | None = None
    finance_budget_status: str | None = None
    purchase_order_required: str | None = None
    milestones: list[Milestone] = []
    finance_reasons: list[str] = []
    warnings: list[str] = []


class TermsUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")

    acknowledge_warnings: bool = False

    def changes(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


class RequestTermsUpdate(TermsUpdate):
    revision: int = Field(default=1, ge=1)

"""The document review agent's core rules, blockers 18, 19 and 20."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import document_review, external_copy

TEMPLATES = (
    Path(__file__).resolve().parents[3] / "Legal Platform Contract Templates (Placeholder Ready)"
)


def _matter() -> SimpleNamespace:
    return SimpleNamespace(
        confirmed_values={}, privacy_flag=False, privacy_reasons=[], value_amount=None
    )


def test_malformed_agent_output_is_a_failed_review_not_an_empty_one():
    outcome, error, findings, _ = document_review.parse_agent_output(
        {"findings": [{"severity": "catastrophic", "title": "x"}]}, {}
    )
    assert outcome == "malformed"
    assert error and "does not match its contract" in error
    assert findings == []
    blocks = document_review.agent_blocks(
        SimpleNamespace(agent_outcome="malformed", override_reason=None), [], False, "generate"
    )
    assert blocks and "could not run" in blocks[0]


def test_unusable_and_conflicting_values_are_flagged_and_a_change_breaks_the_fingerprint():
    declared = [
        {"name": "purpose", "label": "Purpose", "type": "string", "mandatory": True},
        {"name": "counterparty_name", "label": "Counterparty", "type": "string", "mandatory": True},
    ]
    counterparty = SimpleNamespace(
        legal_name="Lagos Data Institute", registration_number="RC-1", addresses=[]
    )
    answers = {"counterparty_legal_name": "Lagos Data Institution Limited"}
    found = document_review.pre_rule_findings(
        declared,
        {"purpose": "see email", "counterparty_name": "Lagos Data Institute"},
        {"purpose": "intake", "counterparty_name": "counterparty"},
        answers,
        counterparty,
        _matter(),
        lambda addresses: None,
    )
    categories = {(f["category"], f["field"]) for f in found}
    assert ("unusable_value", "purpose") in categories
    assert ("conflict", "counterparty_name") in categories

    before = document_review.fingerprint("unusable_value", "purpose", [{"value": "see email"}])
    same = document_review.fingerprint("unusable_value", "purpose", [{"value": "See  email."}])
    after = document_review.fingerprint("unusable_value", "purpose", [{"value": "TBD"}])
    assert before == same
    assert before != after


@pytest.mark.skipif(not TEMPLATES.exists(), reason="The legal team's templates are not present.")
def test_the_external_copy_drops_internal_material_and_keeps_every_word_and_number():
    source = next(TEMPLATES.glob("*Service Level*.docx")).read_bytes()
    result = external_copy.make(source, internal_title="DSN Service Level Agreement Template")

    def words(data: bytes) -> list[str]:
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
        return [
            re.sub(r"<[^>]+>", "", p) for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)
        ]

    assert [w for w in words(result.data) if w.strip()] == [
        w for w in words(source) if w.strip() and not external_copy.INSTRUCTION.match(w)
    ]
    cleaned = zipfile.ZipFile(io.BytesIO(result.data))
    assert b"w:highlight" not in cleaned.read("word/document.xml")
    core = cleaned.read("docProps/core.xml").decode()
    assert "Template" not in core and "Placeholder" not in core

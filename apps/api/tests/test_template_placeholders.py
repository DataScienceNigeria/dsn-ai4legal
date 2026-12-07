"""Template placeholders: the upload check and the generation rules."""

import zipfile
from io import BytesIO

import pytest

from app.core.errors import Refused
from app.domain.template_fields import declarations
from app.services import template_check
from app.services.generation import generate

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(paragraphs: list[list[str]], header: str | None = None) -> bytes:
    """Each paragraph is a list of runs, so a placeholder can be split across them."""

    def para(runs):
        return (
            "<w:p>"
            + "".join(f"<w:r><w:t xml:space='preserve'>{run}</w:t></w:r>" for run in runs)
            + "</w:p>"
        )

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        body = "".join(para(runs) for runs in paragraphs)
        archive.writestr(
            "word/document.xml",
            f"<?xml version='1.0'?><w:document xmlns:w='{WORD}'>"
            f"<w:body>{body}</w:body></w:document>",
        )
        if header:
            archive.writestr(
                "word/header1.xml",
                f"<?xml version='1.0'?><w:hdr xmlns:w='{WORD}'>{para([header])}</w:hdr>",
            )
    return buffer.getvalue()


def test_upload_check_reads_split_runs_and_names_each_problem():
    clean = template_check.scan(
        _docx([["Between {{", "entity_", "name}} and {{counterparty_name}}."]])
    )
    assert clean.placeholders == ["entity_name", "counterparty_name"]
    assert clean.errors == []

    report = template_check.scan(
        _docx(
            [
                ["Unknown {{favourite_colour}}."],
                ["Obsolete {{requesting_entity_name}}."],
                ["Malformed {{Entity Name}} and [Company Name] and .........."],
                ["Drafting note: confirm with finance."],
            ],
            header="Header {{project_name}}",
        )
    )
    kinds = sorted(problem.kind for problem in report.errors)
    assert kinds == [
        "drafting_note",
        "malformed",
        "malformed",
        "malformed",
        "obsolete",
        "unknown",
    ]
    assert "project_name" in report.placeholders
    assert all(problem.location for problem in report.errors)


BODY = [
    {"key": "p", "number": "1", "heading": "Parties", "text": "Between {{entity_name}}."},
    {"key": "r", "number": "2", "heading": "Related", "text": "{{related_agreements}}"},
    {"key": "n", "number": "3", "heading": "Notices", "text": "Telephone: {{entity_notice_phone}}"},
    {
        "key": "s",
        "number": "4",
        "heading": "For {{entity_name}}",
        "text": "Name: {{entity_signatory_name}}\n\nSignature: {{entity_signature}}",
    },
]


def _generate(facts):
    return generate(
        template_reference="TPL-TEST-v1.0",
        body=BODY,
        declared_variables=declarations(
            [
                "entity_name",
                "related_agreements",
                "entity_notice_phone",
                "entity_signatory_name",
                "entity_signature",
            ]
        ),
        facts=facts,
        clause_texts={},
    )


def test_generation_stops_on_required_and_applies_omission_rules():
    with pytest.raises(Refused) as refused:
        _generate({"entity_name": "Data Science Nigeria"})
    assert any("Entity signatory name" in reason for reason in refused.value.reasons)

    result = _generate(
        {
            "entity_name": "Data Science Nigeria",
            "entity_signatory_name": "Bayo Adekanmbi",
            "entity_signature": "______________________________",
        }
    )
    text = "\n".join(f"{block.heading}\n{block.text}" for block in result.blocks)
    assert "Related" not in text
    assert "Telephone: Not applicable" in text
    assert "For Data Science Nigeria" in text and "Name: Bayo Adekanmbi" in text
    assert "{{" not in text

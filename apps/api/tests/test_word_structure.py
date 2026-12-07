"""Word numbering, structural roles and generation from the template's own file.

Release blockers 6 and 8: clause numbers must be the ones Word shows, the title,
parties and execution blocks must never be numbered, and a generated document
must keep the template's styles, numbering, tables, headers and footers.
"""

import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from app.core.errors import Refused
from app.domain import template_fields
from app.services import docx_structure, structure_checks, template_check
from app.services.generation import generate_from_word

TEMPLATES = (
    Path(__file__).resolve().parents[3] / "Legal Platform Contract Templates (Placeholder Ready)"
)
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W}">
  <w:abstractNum w:abstractNumId="0">
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
      <w:lvlText w:val="%1."/></w:lvl>
    <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
      <w:lvlText w:val="%1.%2"/></w:lvl>
    <w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/>
      <w:lvlText w:val="(%3)"/></w:lvl>
  </w:abstractNum>
  <w:abstractNum w:abstractNumId="1">
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="upperLetter"/>
      <w:lvlText w:val="%1."/></w:lvl>
  </w:abstractNum>
  <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
  <w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
  <w:num w:numId="3"><w:abstractNumId w:val="0"/>
    <w:lvlOverride w:ilvl="1"><w:startOverride w:val="5"/></w:lvlOverride>
  </w:num>
</w:numbering>"""

STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
  <w:style w:type="paragraph" w:styleId="Clause1"><w:name w:val="Clause 1"/>
    <w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>
</w:styles>"""


def _para(text: str, num: int | None = None, level: int = 0, style: str = "") -> str:
    ppr = ""
    if style or num is not None:
        numpr = (
            f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num}"/></w:numPr>'
            if num is not None
            else ""
        )
        pstyle = f'<w:pStyle w:val="{style}"/>' if style else ""
        ppr = f"<w:pPr>{pstyle}{numpr}</w:pPr>"
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _docx(paragraphs: list[str], numbering: str = NUMBERING) -> bytes:
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}">'
        f"<w:body>{''.join(paragraphs)}</w:body></w:document>"
    )
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/numbering.xml", numbering)
        archive.writestr("word/styles.xml", STYLES)
    return buffer.getvalue()


MULTILEVEL = [
    _para("SERVICES AGREEMENT"),
    _para("This Agreement is made on {{effective_date}} BETWEEN"),
    _para("{{entity_name}} AND {{counterparty_name}}"),
    _para("WHEREAS:"),
    _para("The Supplier provides services.", num=2),
    _para("The Customer wishes to buy them.", num=2),
    _para("NOW IT IS AGREED AS FOLLOWS:"),
    _para("DEFINITIONS", style="Clause1"),
    _para('"Services" means the services in Schedule 1.', num=1, level=1),
    _para("FEES", num=1),
    _para("The fees are set out in clause 2.2.", num=1, level=1),
    _para("Invoices are paid within 30 days.", num=1, level=1),
    _para("late invoices", num=1, level=2),
    _para("disputed invoices", num=1, level=2),
    _para("TERM", num=1),
    _para("an item under a skipped level", num=1, level=2),
    _para("The level it skipped then counts on.", num=1, level=1),
    _para("Restarted list continuing at five.", num=3, level=1),
    _para("Schedule 1"),
    _para("The services."),
    _para("SIGNED for and on behalf of {{entity_name}}"),
    _para("Signature: ____________________"),
]


def test_word_numbering_levels_restarts_overrides_and_roles():
    structure = docx_structure.read(_docx(MULTILEVEL))
    seen = {p.body: (p.role, p.label) for p in structure.paragraphs}

    assert seen["SERVICES AGREEMENT"] == ("title", "")
    assert seen["{{entity_name}} AND {{counterparty_name}}"][0] == "parties"
    assert seen["The Supplier provides services."] == ("recitals", "A.")
    assert seen["The Customer wishes to buy them."] == ("recitals", "B.")
    assert seen["DEFINITIONS"] == ("clause", "1.")
    assert seen['"Services" means the services in Schedule 1.'][1] == "1.1"
    assert seen["FEES"][1] == "2."
    assert seen["Invoices are paid within 30 days."][1] == "2.2"
    assert seen["disputed invoices"][1] == "(b)"
    assert seen["TERM"][1] == "3."
    assert seen["an item under a skipped level"][1] == "(a)"
    assert seen["The level it skipped then counts on."][1] == "3.2"
    assert seen["Restarted list continuing at five."][1] == "1.5"
    assert seen["Signature: ____________________"][0] == "signature"

    blocks = docx_structure.blocks(structure, provenance="template_text")
    numbered = {b["role"]: b["number"] for b in blocks if b["role"] != "clause"}
    assert numbered == {
        "title": "",
        "parties": "",
        "recitals": "",
        "schedule": "Schedule 1",
        "signature": "",
    }
    assert [b["number"] for b in blocks if b["role"] == "clause"] == ["1", "2", "3"]


def test_missing_duplicate_and_dangling_references_block_approval():
    broken = [
        _para("1. Scope"),
        _para("2. Fees. See clause 9.3 and Schedule 4."),
        _para("2. Term"),
        _para("Payment"),
        _para("5. Notices"),
    ]
    items, schedules = structure_checks.items_from_structure(
        docx_structure.read(_docx(broken))
    )
    checks = structure_checks.run(items, schedules)
    blocking = structure_checks.blocking_failures([c.as_dict() for c in checks])

    assert any("2 appears 2 times" in reason for reason in blocking)
    assert any("9.3" in reason for reason in blocking)
    assert any("Schedule 4" in reason for reason in blocking)
    assert any("missing" in reason for reason in blocking)

    corrupt = _docx([_para("SCOPE", num=7)])
    report = template_check.scan(corrupt)
    assert [p.kind for p in report.errors] == ["numbering"]


def _facts(declarations: list[dict], drop: tuple[str, ...] = ()) -> dict:
    samples = {"date": "2026-12-01", "money": "150000", "email": "legal@example.com"}
    return {
        d["name"]: samples.get(d["type"], f"Sample {d['name']}")
        for d in declarations
        if d["name"] not in drop
    }


def _template(name: str) -> bytes:
    path = TEMPLATES / name
    if not path.exists():
        pytest.skip(f"{name} is not in this checkout")
    return path.read_bytes()


@pytest.mark.parametrize(
    ("name", "first_clauses"),
    [
        ("Sub-Grant Agreement Template.docx", ["1", "2", "3", "4"]),
        ("One-sided Non-Disclosure Agreement Template.docx", ["1", "2", "3", "4"]),
    ],
)
def test_generation_fills_the_word_file_and_keeps_its_structure(name, first_clauses):
    source = _template(name)
    declarations = template_fields.declarations(template_check.scan(source).placeholders)
    facts = _facts(declarations)

    result = generate_from_word(
        template_reference="TPL-TEST-1.0",
        source=source,
        declared_variables=declarations,
        facts=facts,
    )
    again = generate_from_word(
        template_reference="TPL-TEST-1.0",
        source=source,
        declared_variables=declarations,
        facts=facts,
    )

    assert result.file == again.file
    assert result.content_hash == again.content_hash
    assert [b.number for b in result.blocks if b.role == "clause"][:4] == first_clauses
    assert all(not b.number for b in result.blocks if b.role in ("title", "parties", "signature"))
    assert b"{{" not in zipfile.ZipFile(BytesIO(result.file)).read("word/document.xml")

    before, after = zipfile.ZipFile(BytesIO(source)), zipfile.ZipFile(BytesIO(result.file))
    assert sorted(before.namelist()) == sorted(after.namelist())
    for part in before.namelist():
        if part.startswith("word/") and "document" not in part and "header" not in part:
            if "footer" not in part and "footnotes" not in part:
                assert before.read(part) == after.read(part), part
    tables = before.read("word/document.xml").count(b"<w:tbl>")
    assert after.read("word/document.xml").count(b"<w:tbl>") == tables


def test_optional_paragraphs_are_removed_and_required_values_refuse():
    source = _template("Sub-Grant Agreement Template.docx")
    declarations = template_fields.declarations(template_check.scan(source).placeholders)

    removed = generate_from_word(
        template_reference="TPL-TEST-1.0",
        source=source,
        declared_variables=declarations,
        facts=_facts(declarations, drop=("milestone_4", "milestone_4_payment")),
    )
    assert removed.removed_paragraphs >= 1
    assert b"milestone_4" not in removed.file

    with pytest.raises(Refused):
        generate_from_word(
            template_reference="TPL-TEST-1.0",
            source=source,
            declared_variables=declarations,
            facts=_facts(declarations, drop=("counterparty_name",)),
        )


def test_placeholders_fill_in_headers_tables_and_split_runs():
    split = (
        '<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>For {{entity_</w:t></w:r>'
        "<w:r><w:t>name}} only</w:t></w:r></w:p>"
    )
    table = (
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>{{counterparty_name}}</w:t></w:r></w:p></w:tc>"
        "</w:tr></w:tbl>"
    )
    buffer = BytesIO(_docx([_para("1. Scope"), split, table]))
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr(
            "word/header1.xml",
            f'<w:hdr xmlns:w="{W}"><w:p><w:r><w:t>{{{{entity_name}}}} confidential</w:t>'
            "</w:r></w:p></w:hdr>",
        )
    source = buffer.getvalue()
    declarations = template_fields.declarations(template_check.scan(source).placeholders)

    result = generate_from_word(
        template_reference="TPL-TEST-1.0",
        source=source,
        declared_variables=declarations,
        facts={"entity_name": "Data Science Nigeria", "counterparty_name": "Acme Ltd"},
    )
    filled = zipfile.ZipFile(BytesIO(result.file))
    body = filled.read("word/document.xml").decode()
    assert "Data Science Nigeria" in filled.read("word/header1.xml").decode()
    first_run = body.split("<w:r>")[2]
    assert "<w:b/>" in first_run
    assert "For Data Science Nigeria" in first_run
    assert "Acme Ltd" in body
    assert "{{" not in body

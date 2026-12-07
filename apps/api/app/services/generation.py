"""Document generation, M04.

Generation is deterministic. Given the same structured facts and the same
template version, the output is byte-identical. Nothing generative happens
here, which is what makes tier 1 auto-issue defensible.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.core.errors import Refused
from app.domain import template_fields
from app.services import (
    docx_fill,
    docx_structure,
    placeholders,
    structure_checks,
    template_check,
)
from app.services.checks import CheckResult
from app.services.hashing import content_hash
from app.services.merge_fields import parse_amount

VARIABLE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)

@dataclass
class GeneratedBlock:
    """One assembled unit, carrying where its text came from."""

    key: str
    number: str
    heading: str
    text: str
    provenance: str
    source_reference: str | None = None
    role: str = ""

    @property
    def novel(self) -> bool:
        return self.provenance == "novel"

@dataclass
class GenerationResult:
    blocks: list[GeneratedBlock]
    values: dict[str, Any]
    checks: list[CheckResult]
    content_hash: str
    template_reference: str
    clause_references: list[str]
    novel_count: int = 0
    open_items: list[str] = field(default_factory=list)
    file: bytes | None = None
    removed_paragraphs: int = 0

    def as_text(self) -> str:
        lines = []
        for block in self.blocks:
            heading = f"{block.number} {block.heading}".strip()
            lines.append(heading)
            lines.append(block.text)
            lines.append("")
        return "\n".join(lines).strip() + "\n"

def _coerce(value: Any, declared_type: str) -> Any:
    if value is None:
        return None
    if declared_type == "date" and isinstance(value, str):
        return date.fromisoformat(value.strip()[:10])
    if declared_type in ("number", "currency", "money"):
        amount = parse_amount(value)
        if amount is None:
            raise ValueError(value)
        return amount
    if declared_type == "boolean":
        return bool(value)
    return value

def _format(value: Any, declared_type: str, fmt: str | None) -> str:
    """Rendering is fixed by declared type, so the same value always reads the
    same way in every document (house style, LOP-M05-US-03)."""
    if value is None:
        return ""
    if declared_type == "date":
        parsed = value if isinstance(value, date) else date.fromisoformat(str(value))
        return parsed.strftime(fmt) if fmt else f"{parsed.day} {parsed:%B %Y}"
    if declared_type in ("number", "currency", "money"):
        return f"{value:,.2f}"
    return str(value)

INVALID = {
    "date": "is not a date. Use the format 2026-12-04.",
    "number": "is not an amount. Use digits, for example 1500000.",
    "currency": "is not an amount. Use digits, for example 1500000.",
    "money": "is not an amount. Use digits, for example 1500000.",
    "email": "is not an email address.",
}

def validate_variables(
    declared: list[dict], supplied: dict[str, Any]
) -> tuple[dict[str, Any], list[str], set[str]]:
    """Resolve declared variables against supplied facts.

    Generation fails safely and reports the missing variable rather than
    emitting a placeholder into a document (LOP-M03-US-04). An optional field
    with no value follows its omission rule: it reads "Not applicable", or its
    name is returned so the paragraph holding it is removed.
    """
    resolved: dict[str, Any] = {}
    missing: list[str] = []
    removed: set[str] = set()

    for declaration in declared:
        name = declaration["name"]
        label = declaration.get("label", name)
        declared_type = declaration.get("type", "string")
        raw = supplied.get(name, declaration.get("default"))
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            omit = declaration.get("omit")
            if omit == "remove":
                removed.add(name)
            elif omit == "not_applicable":
                resolved[name] = template_fields.NOT_APPLICABLE
                continue
            elif declaration.get("mandatory", True):
                missing.append(
                    f"{label} is required by this template and has no value. "
                    f"Enter it or add it to the record it comes from."
                )
            resolved[name] = ""
            continue

        try:
            value = _coerce(raw, declared_type)
        except (TypeError, ValueError):
            missing.append(f"{label} {INVALID.get(declared_type, 'is not valid.')}")
            resolved[name] = ""
            continue
        if declared_type == "email" and not EMAIL.fullmatch(str(raw).strip()):
            missing.append(f"{label} {INVALID['email']}")
        pattern = declaration.get("pattern")
        if pattern and not re.fullmatch(pattern, str(raw)):
            missing.append(
                f"{label} does not satisfy the validation rule declared by the template."
            )
        resolved[name] = _format(value, declared_type, declaration.get("format"))

    return resolved, missing, removed

def omit_paragraphs(text: str, removed: set[str]) -> str:
    """Drop each paragraph that holds a field whose omission rule removes it."""
    if not removed or not text:
        return text
    kept = [
        paragraph
        for paragraph in text.split("\n\n")
        if not any(name in removed for name in VARIABLE.findall(paragraph))
    ]
    return "\n\n".join(kept)

def evaluate_condition(expression: str | None, facts: dict[str, Any]) -> bool:
    """Evaluate a template section condition.

    Conditions are deliberately a tiny language rather than Python, so a
    template cannot execute anything. Supported forms are ``name``,
    ``not name``, ``name == value`` and ``name != value``.
    """
    if not expression:
        return True
    expression = expression.strip()

    negate = expression.startswith("not ")
    if negate:
        expression = expression[4:].strip()

    for operator in ("==", "!="):
        if operator in expression:
            left, right = (part.strip().strip("'\"") for part in expression.split(operator, 1))
            actual = str(facts.get(left, "")).strip()
            result = actual == right if operator == "==" else actual != right
            return not result if negate else result

    value = facts.get(expression)
    truthy = bool(value) and str(value).lower() not in {"false", "no", "0", ""}
    return not truthy if negate else truthy

def generate(
    *,
    template_reference: str,
    body: list[dict],
    declared_variables: list[dict],
    facts: dict[str, Any],
    clause_texts: dict[str, dict],
    expected_parties: list[str] | None = None,
) -> GenerationResult:
    """Assemble a document from a published template version.

    ``clause_texts`` maps a clause reference to its approved record, so the
    assembled document can state where each clause came from.
    """
    values, missing, removed = validate_variables(declared_variables, facts)
    if missing:
        raise Refused(
            "This document cannot be generated from the record as it stands.", missing
        )

    condition_facts = {**facts, **{k: v for k, v in values.items() if v not in (None, "")}}

    blocks: list[GeneratedBlock] = []
    used_clauses: list[str] = []
    counter = 0

    # A template that arrived as a Word file writes its blanks as [Company
    # Name] rather than {{company_name}}, because it was written for a person
    # to fill in. Those are resolved here from the same facts, and anything
    # left over is a refusal: a document that goes out with [Reseller Name]
    # still in it is worse than one that was never produced.
    unresolved: set[str] = set()

    for section in body:
        if not evaluate_condition(section.get("condition"), condition_facts):
            continue

        repeat_over = section.get("repeat_over")
        iterations: list[dict[str, Any]] = [{}]
        if repeat_over:
            rows = facts.get(repeat_over) or []
            if not isinstance(rows, list):
                rows = []
            iterations = [dict(row) for row in rows]
            if not iterations:
                continue

        for index, row in enumerate(iterations, start=1):
            counter += 1
            scope = {**values, **row, "index": index}

            # A bracket blank resolves from the facts, not from the declared
            # variables. `scope` holds what the template declared, and an
            # imported template declares nothing, so resolving blanks against
            # it found an empty dict and reported every one of them missing,
            # including the ones the matter plainly answered.
            blanks = {**condition_facts, **row, "index": index}

            clause_reference = section.get("clause")
            if clause_reference:
                record = clause_texts.get(clause_reference)
                if record is None:
                    raise Refused(
                        "This document cannot be generated.",
                        [
                            f"Clause {clause_reference} is referenced by the template but "
                            "is not an approved, effective version."
                        ],
                    )
                raw_text = record["text"]
                provenance = record.get("provenance", "approved_clause")
                source_reference = clause_reference
                used_clauses.append(clause_reference)
            else:
                raw_text = section.get("text", "")
                provenance = "template_text"
                source_reference = template_reference

            # scope is bound as a default so the substitution cannot pick up a
            # later iteration's values. It is applied immediately here, but a
            # lambda that closes over a loop variable is a bug waiting for
            # someone to move the call.
            def substitute(text: str, scope: dict = scope) -> str:
                return VARIABLE.sub(
                    lambda m: m.group(0)
                    if scope.get(m.group(1)) is None
                    else str(scope[m.group(1)]),
                    text,
                )

            kept_text = omit_paragraphs(raw_text, removed)
            if raw_text.strip() and not kept_text.strip():
                continue
            raw_text = kept_text

            raw_heading = section.get("heading", "")

            if placeholders.is_signature_block(raw_text, raw_heading):
                # Left exactly as the template wrote it. The execution block
                # belongs to signing, not to assembly: who signs, in what
                # capacity and on which line is decided when the signature
                # request is raised, and filling any of it here means putting
                # a name against a line before anyone has agreed to stand
                # behind it. Filling one party's line with the other party's
                # signatory is what happened the first time this was tried.
                # Named placeholders are the exception: {{entity_signatory_name}}
                # says which party it belongs to, so it is filled by name and
                # only the bracket blanks are left for signing.
                rendered = substitute(raw_text)
                heading = substitute(raw_heading)
                provenance = "signature_block"
            else:
                rendered, unfilled = placeholders.resolve(
                    substitute(raw_text), blanks, raw_heading
                )
                heading, unfilled_heading = placeholders.resolve(
                    substitute(raw_heading), blanks, raw_heading
                )
                unresolved.update(unfilled)
                unresolved.update(unfilled_heading)
            number = section.get("number") or (
                "" if provenance == "signature_block" else str(counter)
            )
            if repeat_over:
                number = f"{number}.{index}"

            blocks.append(
                GeneratedBlock(
                    key=section.get("key", f"b{counter}"),
                    number=number,
                    heading=heading,
                    text=rendered.strip(),
                    provenance=provenance,
                    source_reference=source_reference,
                )
            )

    if unresolved:
        # Named with its remedy. "Company Address is missing" and "Company
        # Address is missing, set it once under Administration and every future
        # document takes it from there" are the same fact and different amounts
        # of use.
        raise Refused(
            "This document cannot be generated from the record as it stands.",
            [
                f"{item['label']}: {item['remedy']}"
                for item in placeholders.diagnose(sorted(unresolved))
            ],
        )

    leftover = [
        f"{block.number} {block.heading}".strip() + f": {match.group(0)} was never filled."
        for block in blocks
        for match in VARIABLE.finditer(f"{block.heading}\n{block.text}")
    ]
    if leftover:
        raise Refused(
            "This document still has placeholders the template did not declare.", leftover
        )

    checks = structure_checks.for_blocks(
        [
            {"number": b.number, "heading": b.heading, "text": b.text, "role": b.role}
            for b in blocks
        ],
        expected_parties,
    )

    digest = content_hash(
        template_reference,
        sorted(set(used_clauses)),
        [{"n": b.number, "h": b.heading, "t": b.text} for b in blocks],
    )

    return GenerationResult(
        blocks=blocks,
        values=values,
        checks=checks,
        content_hash=digest,
        template_reference=template_reference,
        clause_references=sorted(set(used_clauses)),
        novel_count=sum(1 for b in blocks if b.novel),
        open_items=[
            f"{c.name.replace('_', ' ')}: {item}"
            for c in checks
            if not c.passed
            for item in c.items
        ],
    )

def _open_items(checks: list[CheckResult]) -> list[str]:
    return [
        f"{c.name.replace('_', ' ')}: {item}"
        for c in checks
        if not c.passed
        for item in c.items
    ]


def generate_from_word(
    *,
    template_reference: str,
    source: bytes,
    declared_variables: list[dict],
    facts: dict[str, Any],
    expected_parties: list[str] | None = None,
) -> GenerationResult:
    """Fill the approved template's own Word file and read the result back."""
    values, missing, removed = validate_variables(declared_variables, facts)
    if missing:
        raise Refused(
            "This document cannot be generated from the record as it stands.", missing
        )
    blanks = {**facts, **{k: v for k, v in values.items() if v not in (None, "")}}
    signing = {d["name"] for d in declared_variables if d.get("source") == "signing"}
    filled = docx_fill.fill(
        source, values=values, removed=removed, blanks=blanks, signing_fields=signing
    )
    if filled.unresolved:
        raise Refused(
            "This document cannot be generated from the record as it stands.",
            [
                f"{item['label']}: {item['remedy']}"
                for item in placeholders.diagnose(filled.unresolved)
            ],
        )
    if filled.leftover:
        raise Refused(
            "This document still has placeholders the template did not declare.",
            filled.leftover,
        )
    if filled.numbering_mismatch:
        raise Refused(
            "The generated document's clause numbering does not match the approved "
            "template, so it has not been produced.",
            filled.numbering_mismatch,
        )

    raw = docx_structure.blocks(
        filled.structure, provenance="template_text", source_reference=template_reference
    )
    blocks = [
        GeneratedBlock(
            key=b["key"],
            number=b["number"],
            heading=b["heading"],
            text=b["text"],
            provenance=b["provenance"],
            source_reference=b["source_reference"],
            role=b["role"],
        )
        for b in raw
    ]
    items, schedules = structure_checks.items_from_structure(filled.structure)
    checks = [
        *structure_checks.run_document(items, schedules, expected_parties),
        template_check.output_check(filled.data),
    ]
    digest = content_hash(
        template_reference,
        [],
        [{"n": b.number, "h": b.heading, "t": b.text} for b in blocks],
    )
    return GenerationResult(
        blocks=blocks,
        values=values,
        checks=checks,
        content_hash=digest,
        template_reference=template_reference,
        clause_references=[],
        novel_count=0,
        open_items=_open_items(checks),
        file=filled.data,
        removed_paragraphs=filled.removed_paragraphs,
    )


def render_docx(result: GenerationResult, title: str) -> bytes:
    """Produce a .docx.

    The archive is written with a fixed timestamp and a fixed member order so
    that regeneration from identical inputs produces an identical file, which
    is what LOP-M04-US-03 requires.
    """
    paragraphs = [f'<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>{_run(title)}</w:p>']
    for block in result.blocks:
        heading = f"{block.number} {block.heading}".strip()
        paragraphs.append(
            f'<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr>{_run(heading)}</w:p>'
        )
        for line in block.text.split("\n"):
            paragraphs.append(f"<w:p>{_run(line)}</w:p>")

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(paragraphs)}</w:body></w:document>"
    )

    members = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
        ),
        "word/document.xml": document,
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, members[name])
    return buffer.getvalue()

def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _run(value: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{_escape(value)}</w:t></w:r>'

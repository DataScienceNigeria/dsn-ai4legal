"""Placeholder checks on a template upload and on an execution copy.

An upload is read in every part Word stores text in: the body, its tables,
headers, footers, footnotes, endnotes and comments. Text is read a paragraph at
a time, so a placeholder Word has split across several runs, as it does after
an edit or a spelling check, is read whole.

Errors refuse the upload: a name not in the field dictionary, an obsolete name,
a malformed placeholder, a square-bracket or dotted blank, a drafting note, or a
placeholder outside the document body, which generation does not carry into the
document. Warnings are reported and do not refuse it: highlighting and comments,
which generation drops, and underline blanks outside a signature block.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from xml.etree import ElementTree

from app.domain import template_fields
from app.services import placeholders
from app.services.docx_import import WORD_NS, NotADocx, paragraph_text, refuse_declarations

MAX_PART_BYTES = 64 * 1024 * 1024

PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml")

PART_NAMES = {
    "document": "the document body",
    "header": "a header",
    "footer": "a footer",
    "footnotes": "a footnote",
    "endnotes": "an endnote",
    "comments": "a comment",
}

ANY_CURLY = re.compile(r"\{\{(.*?)\}\}")
STRAY_BRACES = re.compile(r"\{\{|\}\}|\{|\}")
ANGLE = re.compile(r"<<[^<>\n]{1,60}>>|«[^«»\n]{1,60}»")
DOTTED = re.compile(r"\.{5,}|…{2,}")
UNDERLINE = re.compile(r"_{5,}")
DRAFTING_NOTE = re.compile(
    r"drafting note|note to draft|\bNTD\b|\bnote to legal\b|\binsert (?:name|date|amount)\b",
    re.IGNORECASE,
)


@dataclass
class Problem:
    severity: str
    kind: str
    message: str
    location: str
    excerpt: str
    name: str | None = None

    def as_dict(self) -> dict:
        return {
            "severity": self.severity,
            "kind": self.kind,
            "message": self.message,
            "location": self.location,
            "excerpt": self.excerpt,
            "name": self.name,
        }


@dataclass
class Report:
    placeholders: list[str] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.severity == "error"]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.problems if p.severity == "warning"]

    def as_dict(self) -> dict:
        return {
            "placeholders": self.placeholders,
            "errors": [p.as_dict() for p in self.errors],
            "warnings": [p.as_dict() for p in self.warnings],
        }


def scan(data: bytes) -> Report:
    report = Report()
    seen: dict[str, None] = {}
    for part, root in _parts(data):
        stem = part.split("/")[1].removesuffix(".xml")
        kind = re.sub(r"\d+$", "", stem)
        where = PART_NAMES[kind]
        if stem != kind:
            where = f"{where} ({kind} {stem.removeprefix(kind)})"
        for number, node in enumerate(root.iter(f"{WORD_NS}p"), start=1):
            text = paragraph_text(node)
            if not text and node.find(f".//{WORD_NS}highlight") is None:
                continue
            location = f"{where}, paragraph {number}"
            for name in _check_paragraph(text, kind, location, report):
                seen.setdefault(name, None)
            if node.find(f".//{WORD_NS}highlight") is not None:
                report.problems.append(
                    Problem(
                        "warning",
                        "highlight",
                        "Highlighting is not carried into the generated document.",
                        location,
                        _excerpt(text),
                    )
                )
        if kind == "comments" and root.find(f".//{WORD_NS}comment") is not None:
            report.problems.append(
                Problem(
                    "warning",
                    "comment",
                    "The file has Word comments. They are not carried into the "
                    "generated document; remove them once they are resolved.",
                    where,
                    "",
                )
            )
    report.placeholders = list(seen)
    return report


def _check_paragraph(text: str, kind: str, location: str, report: Report) -> list[str]:
    found: list[str] = []
    add = report.problems.append
    excerpt = _excerpt(text)
    for match in ANY_CURLY.finditer(text):
        raw = match.group(1)
        strict = template_fields.PLACEHOLDER.fullmatch(match.group(0))
        if not strict:
            add(
                Problem(
                    "error",
                    "malformed",
                    f"{match.group(0)} is not a valid placeholder. Use lower-case letters, "
                    "numbers and underscores with no spaces, such as {{counterparty_name}}.",
                    location,
                    excerpt,
                    raw.strip(),
                )
            )
            continue
        name = strict.group(1)
        if kind != "document" and kind != "comments":
            add(
                Problem(
                    "error",
                    "unsupported",
                    f"{{{{{name}}}}} is in {PART_NAMES[kind]}. Generation fills the "
                    "document body only; move it into the body.",
                    location,
                    excerpt,
                    name,
                )
            )
        elif name in template_fields.OBSOLETE:
            add(
                Problem(
                    "error",
                    "obsolete",
                    f"{{{{{name}}}}} is no longer used. Use "
                    f"{{{{{template_fields.OBSOLETE[name]}}}}} instead.",
                    location,
                    excerpt,
                    name,
                )
            )
        elif name not in template_fields.FIELDS:
            add(
                Problem(
                    "error",
                    "unknown",
                    f"{{{{{name}}}}} is not in the field dictionary. Check the spelling, "
                    "or ask an administrator to add the field.",
                    location,
                    excerpt,
                    name,
                )
            )
        elif kind == "document":
            found.append(name)

    remainder = ANY_CURLY.sub("", text)
    if STRAY_BRACES.search(remainder):
        add(
            Problem(
                "error",
                "malformed",
                "A curly bracket is not part of a complete {{placeholder}}. Close it, or "
                "remove it.",
                location,
                excerpt,
            )
        )
    for label in placeholders.find(text):
        add(
            Problem(
                "error",
                "malformed",
                f"[{label}] is a square-bracket blank. Replace it with a {{{{placeholder}}}} "
                "from the field dictionary.",
                location,
                excerpt,
            )
        )
    if ANGLE.search(text):
        add(
            Problem(
                "error",
                "malformed",
                "Angle-bracket merge fields are not supported.",
                location,
                excerpt,
            )
        )
    if DOTTED.search(text):
        add(
            Problem(
                "error",
                "malformed",
                "A dotted line is a blank. Replace it with a {{placeholder}}.",
                location,
                excerpt,
            )
        )
    if DRAFTING_NOTE.search(text):
        add(
            Problem(
                "error",
                "drafting_note",
                "This reads as a drafting note. Remove it before the template is used.",
                location,
                excerpt,
            )
        )
    if UNDERLINE.search(text) and not placeholders.is_signature_block(text):
        add(
            Problem(
                "warning",
                "underline_blank",
                "An underline blank outside a signature block is left as a line in the document.",
                location,
                excerpt,
            )
        )
    return found


def execution_problems(blocks: list[dict], declarations: list[dict], values: dict) -> list[str]:
    """What stops a document being sent for signature.

    A generated document is rebuilt from text, so it carries no highlighting;
    what remains to check is text that was never filled and required fields
    with no value.
    """
    problems: list[str] = []
    for block in blocks:
        where = f"{block.get('number', '')} {block.get('heading', '')}".strip() or "a block"
        text = f"{block.get('heading', '')}\n{block.get('text', '')}"
        for match in ANY_CURLY.finditer(text):
            problems.append(f"{where}: {match.group(0)} was never filled.")
        if not placeholders.is_signature_block(block.get("text", ""), block.get("heading", "")):
            for label in placeholders.find(text):
                problems.append(f"{where}: [{label}] was never filled.")
        if DOTTED.search(text):
            problems.append(f"{where}: a dotted blank is still in the text.")
        if DRAFTING_NOTE.search(text):
            problems.append(f"{where}: a drafting note is still in the text.")
    for declaration in declarations:
        if declaration.get("mandatory", True) and values.get(declaration["name"]) in (None, ""):
            problems.append(f"{declaration.get('label', declaration['name'])} has no value.")
    return problems


def _parts(data: bytes):
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise NotADocx(
            "That file could not be read as a Word document. Save it as .docx and try again."
        ) from exc
    with archive:
        names = sorted(n for n in archive.namelist() if PARTS.fullmatch(n))
        if "word/document.xml" not in names:
            raise NotADocx("That file has no Word document body.")
        names.remove("word/document.xml")
        for name in ["word/document.xml", *names]:
            entry = archive.getinfo(name)
            if entry.file_size > MAX_PART_BYTES:
                raise NotADocx(f"{name} expands past the 64 MB limit and has not been read.")
            xml = archive.read(name)
            refuse_declarations(xml)
            try:
                yield name, ElementTree.fromstring(xml)
            except ElementTree.ParseError as exc:
                raise NotADocx(f"{name} in that Word file could not be parsed.") from exc


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= 160 else f"{flat[:157]}..."


SAMPLES: dict[str, object] = {
    "date": "2026-01-15",
    "money": "1234567.89",
    "email": "rehearsal@example.com",
}


def rehearse(body: list[dict], declarations: list[dict]) -> list[str]:
    """Generate once with a sample value in every field and report what failed.

    Run before a template is published: each sample must land in the document
    and no placeholder may be left, so a field that the template spells one way
    and the dictionary another is caught before anyone relies on it.
    """
    from app.core.errors import Refused
    from app.services.generation import generate

    written = "\n".join(f"{b.get('heading', '')}\n{b.get('text', '')}" for b in body)
    absent = [
        f"{item.get('label', item['name'])} is declared but no longer appears in the template."
        for item in declarations
        if f"{{{{{item['name']}}}}}" not in written
    ]
    if absent:
        return absent
    samples = {
        item["name"]: SAMPLES.get(item.get("type", "text"), f"Sample {item['name']}")
        for item in declarations
    }
    try:
        result = generate(
            template_reference="rehearsal",
            body=body,
            declared_variables=declarations,
            facts=samples,
            clause_texts={},
        )
    except Refused as refusal:
        return refusal.reasons or [refusal.detail]
    text = "\n".join(f"{b.heading}\n{b.text}" for b in result.blocks)
    return [
        f"{item.get('label', item['name'])} was not placed in the document."
        for item in declarations
        if result.values.get(item["name"]) and result.values[item["name"]] not in text
    ]

"""Generation inside the template's own Word file, release blockers 6 and 8.

The stored source document is the document. Placeholders are replaced where
they sit, in the body, tables, headers, footers, footnotes and endnotes, so the
styles, numbering, tables, spacing and signature layout the Legal team drafted
all survive. A placeholder that Word split across runs is merged into the first
run, which keeps that run's formatting.

A paragraph that holds an optional field whose omission rule is ``remove`` is
taken out whole, and Word renumbers what follows. The clause numbers of the
result are then compared with the template's own numbers minus the paragraphs
removed on purpose; any other difference refuses the document.

The output is deterministic: parts are written in the source order with a fixed
timestamp, so the same template and the same facts give the same bytes.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO

from lxml import etree

from app.domain import template_fields
from app.services import docx_structure, placeholders
from app.services.docx_structure import Numbering, Structure, W

FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
VARIABLE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
FILLED_PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


@dataclass
class Filled:
    data: bytes
    structure: Structure
    removed_paragraphs: int = 0
    unresolved: list[str] = field(default_factory=list)
    leftover: list[str] = field(default_factory=list)
    numbering_mismatch: list[str] = field(default_factory=list)


def _own_texts(paragraph) -> list:
    return [
        node
        for node in paragraph.iter(W + "t")
        if next(node.iterancestors(W + "p"), None) is paragraph
    ]


def _replace_span(texts: list, starts: list[int], begin: int, end: int, value: str) -> None:
    first = None
    for node, offset in zip(texts, starts, strict=True):
        content = node.text or ""
        stop = offset + len(content)
        if stop <= begin or offset >= end:
            continue
        local_begin = max(begin - offset, 0)
        local_end = min(end - offset, len(content))
        if first is None:
            first = node
            node.text = content[:local_begin] + value + content[local_end:]
        else:
            node.text = content[local_end:]
        _unhighlight(node.getparent())
        node.set(XML_SPACE, "preserve")


def _unhighlight(run) -> None:
    properties = run.find(W + "rPr") if run is not None else None
    if properties is None:
        return
    for mark in properties.findall(W + "highlight"):
        properties.remove(mark)


def _break_lines(paragraph) -> None:
    for node in _own_texts(paragraph):
        content = node.text or ""
        if "\n" not in content:
            continue
        pieces = content.split("\n")
        node.text = pieces[0]
        anchor = node
        for piece in pieces[1:]:
            br = etree.Element(W + "br")
            anchor.addnext(br)
            text = etree.Element(W + "t")
            text.text = piece
            text.set(XML_SPACE, "preserve")
            br.addnext(text)
            anchor = text


def _fill_paragraph(paragraph, lookup) -> bool:
    texts = _own_texts(paragraph)
    if not texts:
        return False
    starts: list[int] = []
    position = 0
    for node in texts:
        starts.append(position)
        position += len(node.text or "")
    whole = "".join(node.text or "" for node in texts)
    matches = []
    for pattern in (VARIABLE, placeholders.PLACEHOLDER):
        for match in pattern.finditer(whole):
            replacement = lookup(match, whole)
            if replacement is not None:
                matches.append((match.start(), match.end(), replacement))
    matches.sort(reverse=True)
    taken_until = None
    for begin, end, value in matches:
        if taken_until is not None and end > taken_until:
            continue
        _replace_span(texts, starts, begin, end, value)
        taken_until = begin
    if not matches:
        return False
    _unhighlight(paragraph.find(W + "pPr"))
    _break_lines(paragraph)
    return True


def _remove(paragraph) -> None:
    parent = paragraph.getparent()
    if parent is None:
        return
    if parent.tag == W + "tc" and len(parent.findall(W + "p")) == 1:
        for child in list(paragraph):
            if child.tag != W + "pPr":
                paragraph.remove(child)
        return
    parent.remove(paragraph)


def _serialise(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _write(archive: zipfile.ZipFile, replaced: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            info = zipfile.ZipInfo(entry.filename, date_time=FIXED_ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            out.writestr(info, replaced.get(entry.filename) or archive.read(entry.filename))
    return buffer.getvalue()


def fill(
    source: bytes,
    *,
    values: dict[str, object],
    removed: set[str],
    blanks: dict[str, object],
    signing_fields: set[str] | None = None,
) -> Filled:
    """Fill the stored Word file with the resolved values.

    ``values`` are the declared fields already formatted for the document;
    ``removed`` names the optional fields whose paragraphs are taken out;
    ``blanks`` answers bracket blanks such as [Company Name] from the facts.
    """
    signing_fields = signing_fields or set()
    archive = docx_structure.open_docx(source)
    with archive:
        document = docx_structure.read_part(archive, "word/document.xml")
        if document is None:
            raise docx_structure.docx_import.NotADocx("That file has no Word document body.")
        numbering_root = docx_structure.read_part(archive, "word/numbering.xml")
        styles_root = docx_structure.read_part(archive, "word/styles.xml")

        every = docx_structure.body_paragraphs(document)
        skip: set[int] = set()
        for position, node in enumerate(every, start=1):
            if next(node.iterancestors(W + "p"), None) is not None:
                continue
            names = set(VARIABLE.findall(docx_structure.docx_import.paragraph_text(node)))
            if names & removed:
                skip.add(position)
                skip.update(
                    every.index(child) + 1 for child in node.iter(W + "p") if child is not node
                )
        expected = docx_structure.structure_of(
            document, Numbering(numbering_root, styles_root), skip
        )
        signing_paragraphs = docx_structure.signature_paragraphs(expected)
        signing_nodes = {every[index - 1] for index in signing_paragraphs}

        unresolved: list[str] = []
        leftover: list[str] = []

        def lookup_for(paragraph, where: str):
            def lookup(match: re.Match[str], whole: str) -> str | None:
                if match.re is VARIABLE:
                    name = match.group(1)
                    value = values.get(name)
                    if value is None:
                        leftover.append(f"{where}: {match.group(0)} was never filled.")
                        return None
                    if value == "" and name in signing_fields:
                        return template_fields.SIGNING_LINE
                    return str(value)
                label = match.group(1).strip()
                if placeholders.normalise(label) in placeholders.NOT_A_BLANK:
                    return None
                filled, missing = placeholders.resolve(match.group(0), blanks)
                if missing:
                    signing = paragraph in signing_nodes or placeholders.is_signature_block(whole)
                    if not signing:
                        unresolved.extend(missing)
                    return None
                return filled

            return lookup

        replaced: dict[str, bytes] = {}
        parts = sorted(name for name in archive.namelist() if FILLED_PARTS.fullmatch(name))
        removed_count = 0
        for name in parts:
            root = (
                document if name == "word/document.xml" else docx_structure.read_part(archive, name)
            )
            if root is None:
                continue
            where = "the document body" if name == "word/document.xml" else name.split("/")[1]
            doomed = []
            changed = False
            for paragraph in list(root.iter(W + "p")):
                text = docx_structure.docx_import.paragraph_text(paragraph)
                if removed and set(VARIABLE.findall(text)) & removed:
                    if next(paragraph.iterancestors(W + "p"), None) is None:
                        doomed.append(paragraph)
                    continue
                changed = _fill_paragraph(paragraph, lookup_for(paragraph, where)) or changed
            for paragraph in doomed:
                _remove(paragraph)
            removed_count += len(doomed)
            if changed or doomed:
                replaced[name] = _serialise(root)

        data = _write(archive, replaced)

    result = docx_structure.read(data)
    mismatch = compare_numbering(expected, result)
    return Filled(
        data=data,
        structure=result,
        removed_paragraphs=removed_count,
        unresolved=sorted(set(unresolved)),
        leftover=leftover,
        numbering_mismatch=mismatch,
    )


def _numbered(structure: Structure) -> list[str]:
    return [
        p.number
        for p in structure.paragraphs
        if p.decimal and not p.in_table and p.role not in ("title", "parties", "signature")
    ]


def compare_numbering(expected: Structure, actual: Structure) -> list[str]:
    """Where the generated numbering differs from the template's, in plain words."""
    want = _numbered(expected)
    got = _numbered(actual)
    if want == got:
        return []
    problems: list[str] = []
    for position, (a, b) in enumerate(zip(want, got, strict=False), start=1):
        if a != b:
            problems.append(
                f"Numbered paragraph {position} reads {b} in the generated document but "
                f"{a} in the approved template."
            )
            break
    if len(want) != len(got):
        problems.append(
            f"The approved template has {len(want)} numbered paragraphs once the omitted "
            f"ones are taken out, and the generated document has {len(got)}."
        )
    return problems

"""The clean external copy of a reviewed document, blocker 20.

The internal copy is what Legal reviewed and approved, and it stays as it is.
The external copy is what goes to the counterparty and to signature: the same
wording and the same numbering, with the material that was only ever meant for
the legal team taken out. That is comment anchors and comment text,
highlighting, header and footer bars that name the template, the matter or an
internal status, unnumbered drafting instructions, the platform's own title
line on a rendered copy, and the file properties that carry template names and
authors. Provenance stays in the platform, not in the file.

The copy is verified before it is returned. Every paragraph of the original
that was not removed as an artefact must appear in the copy with the same text
and the same numbering, in the same order. Anything else refuses the copy.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO

from lxml import etree

from app.services.docx_fill import FIXED_ZIP_TIMESTAMP
from app.services.template_check import DRAFTING_NOTE

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
CORE_CLEARED = (
    "{http://purl.org/dc/elements/1.1/}title",
    "{http://purl.org/dc/elements/1.1/}subject",
    "{http://purl.org/dc/elements/1.1/}description",
    "{http://purl.org/dc/elements/1.1/}creator",
    "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}keywords",
    "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}category",
    "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}lastModifiedBy",
)
APP_CLEARED = (
    "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Template",
    "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Company",
    "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Manager",
)
TEXT_PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml")
BAR_PARTS = re.compile(r"word/(header|footer)\d*\.xml")
COMMENT_PARTS = re.compile(r"word/comments(Extended|Ids|Extensible)?\.xml")

INTERNAL_BAR = re.compile(
    r"placeholder[- ]ready|\btemplate\b|\binternal\b|for legal (team )?use|legal platform|"
    r"\bdraft(ing)?\b|do not send|not for (circulation|distribution)|"
    r"\bTPL-[A-Z0-9-]+|\b[A-Z]{2,4}-[A-Z]{2,4}-\d{4}-\d{3,5}\b",
    re.IGNORECASE,
)
INSTRUCTION = re.compile(
    r"^\s*[\[(]?\s*(drafting (note|instruction|guidance)s?|guidance note"
    r"|note to (draft|drafter|legal)|instructions? to (the )?(drafter|legal)"
    r"|internal note|placeholder[- ]ready)\b",
    re.IGNORECASE,
)


class ExternalCopyFailed(ValueError):
    """The cleaned copy would not have said what the reviewed copy says."""


@dataclass
class ExternalCopy:
    data: bytes
    removed: list[str] = field(default_factory=list)
    paragraphs: int = 0


def _text(paragraph) -> str:
    return "".join(node.text or "" for node in paragraph.iter(f"{W}t", f"{W}delText"))


def _numbering(paragraph) -> str:
    num = paragraph.find(f"{W}pPr/{W}numPr")
    if num is None:
        return ""
    ident = num.find(f"{W}numId")
    level = num.find(f"{W}ilvl")
    ident_value = ident.get(f"{W}val") if ident is not None else ""
    level_value = level.get(f"{W}val") if level is not None else "0"
    return f"{ident_value}:{level_value}"


def _style(paragraph) -> str:
    style = paragraph.find(f"{W}pPr/{W}pStyle")
    return style.get(f"{W}val", "") if style is not None else ""


def _signature(root) -> list[tuple[str, str]]:
    return [(_text(p), _numbering(p)) for p in root.iter(f"{W}p")]


def _drop(paragraph) -> None:
    parent = paragraph.getparent()
    if parent is None:
        return
    if parent.tag == f"{W}tc" and len(parent.findall(f"{W}p")) == 1:
        for child in list(paragraph):
            if child.tag != f"{W}pPr":
                paragraph.remove(child)
        return
    parent.remove(paragraph)


def _strip_marks(root, part: str, removed: list[str]) -> None:
    highlights = list(root.iter(f"{W}highlight"))
    for node in highlights:
        node.getparent().remove(node)
    if highlights:
        removed.append(f"{part}: {len(highlights)} highlighted runs unhighlighted")
    anchors = list(root.iter(f"{W}commentRangeStart", f"{W}commentRangeEnd"))
    for node in anchors:
        node.getparent().remove(node)
    references = list(root.iter(f"{W}commentReference"))
    for node in references:
        run = node.getparent()
        if run.tag == f"{W}r" and all(
            child.tag in (f"{W}rPr", f"{W}commentReference") for child in run
        ):
            run.getparent().remove(run)
        else:
            run.remove(node)
    if references:
        removed.append(f"{part}: {len(references)} comment anchors")


def _artefacts(root, part: str, internal_title: str | None) -> list[tuple[object, str]]:
    found: list[tuple[object, str]] = []
    bars = bool(BAR_PARTS.fullmatch(part))
    for paragraph in root.iter(f"{W}p"):
        text = _text(paragraph).strip()
        if not text:
            continue
        if bars and INTERNAL_BAR.search(text):
            found.append((paragraph, f'{part}: internal bar "{text[:80]}"'))
        elif (
            not bars
            and not _numbering(paragraph)
            and (INSTRUCTION.match(text) or (text.startswith("[") and DRAFTING_NOTE.search(text)))
        ):
            found.append((paragraph, f'{part}: drafting instruction "{text[:80]}"'))
        elif (
            not bars
            and internal_title
            and _style(paragraph) == "Title"
            and text == internal_title.strip()
        ):
            found.append((paragraph, f'{part}: internal title "{text[:80]}"'))
    return found


def _clean_properties(root, names: tuple[str, ...], part: str, removed: list[str]) -> bool:
    changed = False
    for name in names:
        for node in root.iter(name):
            if (node.text or "").strip():
                removed.append(f'{part}: {etree.QName(node).localname} "{node.text.strip()[:60]}"')
                node.text = ""
                changed = True
    return changed


def _serialise(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def make(data: bytes, internal_title: str | None = None) -> ExternalCopy:
    """Return the external copy of ``data``, verified against it."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExternalCopyFailed("The document is not a Word file.") from exc

    replaced: dict[str, bytes] = {}
    removed: list[str] = []
    paragraphs = 0
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    with archive:
        for name in archive.namelist():
            if TEXT_PARTS.fullmatch(name):
                root = etree.fromstring(archive.read(name), parser)
                before = _signature(root)
                artefacts = _artefacts(root, name, internal_title)
                artefact_ids = {id(p) for p, _ in artefacts}
                expected = [
                    sig
                    for p, sig in zip(list(root.iter(f"{W}p")), before, strict=True)
                    if id(p) not in artefact_ids
                ]
                for paragraph, label in artefacts:
                    _drop(paragraph)
                    removed.append(label)
                _strip_marks(root, name, removed)
                after = [sig for sig in _signature(root) if sig[0] or sig[1]]
                if after != [sig for sig in expected if sig[0] or sig[1]]:
                    raise ExternalCopyFailed(
                        f"Cleaning {name} would have changed its wording or numbering."
                    )
                paragraphs += len(after)
                replaced[name] = _serialise(root)
            elif COMMENT_PARTS.fullmatch(name):
                root = etree.fromstring(archive.read(name), parser)
                if len(root):
                    removed.append(f"{name}: {len(root)} comments")
                    for child in list(root):
                        root.remove(child)
                    replaced[name] = _serialise(root)
            elif name == "docProps/core.xml":
                root = etree.fromstring(archive.read(name), parser)
                if _clean_properties(root, CORE_CLEARED, name, removed):
                    replaced[name] = _serialise(root)
            elif name == "docProps/app.xml":
                root = etree.fromstring(archive.read(name), parser)
                if _clean_properties(root, APP_CLEARED, name, removed):
                    replaced[name] = _serialise(root)

        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                info = zipfile.ZipInfo(entry.filename, date_time=FIXED_ZIP_TIMESTAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                out.writestr(info, replaced.get(entry.filename) or archive.read(entry.filename))
    return ExternalCopy(buffer.getvalue(), removed, paragraphs)

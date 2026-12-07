"""Word import and candidate clause extraction, LOP-M03-US-07.

Existing templates are the accumulated judgement of the legal function, so the
import keeps what makes them ours: the source file is hashed and retained, every
candidate clause records the paragraph range it came from, and nothing becomes
approved without a clause owner saying so.

The breakdown is deterministic. A model would give a smoother split, but an
import that produces a different library on a second run is not provenance.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree

WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

CATEGORY_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("LIAB", ("limitation of liability", "liability", "indemnit")),
    ("CONF", ("confidential", "non-disclosure", "secrecy")),
    ("DP", ("data protection", "personal data", "privacy", "ndpa", "gdpr")),
    (
        "IP",
        ("intellectual property", "ownership of", "copyright", "licence", "license", "invention"),
    ),
    ("TERM", ("termination", "term and termination", "expiry")),
    ("LAW", ("governing law", "jurisdiction")),
    ("DISP", ("dispute", "arbitration", "mediation")),
    ("PAY", ("payment", "fees", "invoice", "consideration", "rent", "deposit")),
    ("WARR", ("warrant", "representation")),
    ("FM", ("force majeure",)),
    ("ASSN", ("assignment", "novation")),
    ("NOTC", ("notices",)),
)

#: A Word template is prose. Anything claiming to expand past this is either
#: corrupt or a decompression bomb, and either way it is not a template.
MAX_DOCUMENT_XML_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class Paragraph:
    index: int
    text: str
    style: str


@dataclass
class CandidateClause:
    number: str
    heading: str
    text: str
    proposed_category: str | None
    first_paragraph: int
    last_paragraph: int
    confidence: float
    role: str = "clause"

    def as_dict(self) -> dict:
        return {
            "number": self.number,
            "role": self.role,
            "heading": self.heading,
            "text": self.text,
            "proposed_category": self.proposed_category,
            "first_paragraph": self.first_paragraph,
            "last_paragraph": self.last_paragraph,
            "confidence": round(self.confidence, 2),
            "decision": "pending",
        }


class NotADocx(ValueError):
    """The upload is not a readable Word file."""


DECLARATION = re.compile(rb"<!\s*(?:doctype|entity)", re.IGNORECASE)


def refuse_declarations(xml: bytes) -> None:
    """Refuse a part that declares a document type or entity anywhere in it.

    Word never writes one, and without a DTD the parser has no entity to
    expand or fetch. The whole part is scanned: a prolog padded with comments
    pushes a declaration past any fixed-length prefix.
    """
    if DECLARATION.search(xml):
        raise NotADocx(
            "That file declares an XML document type or entity. A Word template does not, "
            "and it has not been parsed."
        )


def read_paragraphs(data: bytes) -> list[Paragraph]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > MAX_DOCUMENT_XML_BYTES:
                raise NotADocx(
                    "That file expands to more than 64 MB of document body, which no template "
                    "does. It has not been read."
                )
            with archive.open(entry) as stream:
                xml = stream.read(MAX_DOCUMENT_XML_BYTES + 1)
            if len(xml) > MAX_DOCUMENT_XML_BYTES:
                raise NotADocx(
                    "That file expands past the 64 MB limit for a template body. It has not "
                    "been read."
                )
    except (zipfile.BadZipFile, KeyError) as exc:
        raise NotADocx(
            "That file could not be read as a Word document. Save it as .docx and try again."
        ) from exc

    refuse_declarations(xml)

    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise NotADocx("That Word file has a document body that could not be parsed.") from exc

    body = root.find(f"{WORD_NS}body")
    paragraphs: list[Paragraph] = []
    counter = 0

    for node in list(body if body is not None else root):
        if node.tag == f"{WORD_NS}tbl":
            for paragraph_node in _table_paragraphs(node):
                built = _paragraph(paragraph_node, counter)
                if built:
                    paragraphs.append(built)
                    counter += 1
            continue
        for paragraph_node in node.iter(f"{WORD_NS}p"):
            built = _paragraph(paragraph_node, counter)
            if built:
                paragraphs.append(built)
                counter += 1

    return paragraphs


def paragraph_text(node) -> str:
    """The paragraph's text with its line breaks and tabs kept.

    A notice block written as "Attention: ...", "Address: ..." on separate lines
    of one paragraph otherwise reads back as a single run-on line.
    """
    parts: list[str] = []
    for element in node.iter():
        if element.tag == f"{WORD_NS}t":
            parts.append(element.text or "")
        elif element.tag in (f"{WORD_NS}br", f"{WORD_NS}cr"):
            parts.append("\n")
        elif element.tag == f"{WORD_NS}tab":
            parts.append(" ")
    return "\n".join(line.strip() for line in "".join(parts).split("\n")).strip()


def _paragraph(node, index: int) -> Paragraph | None:
    text = paragraph_text(node)
    if not text:
        return None
    style_node = node.find(f"{WORD_NS}pPr/{WORD_NS}pStyle")
    style = style_node.get(f"{WORD_NS}val", "") if style_node is not None else ""
    return Paragraph(index=index, text=text, style=style)


def _looks_like_parallel_blocks(rows: list[list]) -> bool:
    """Whether this table is two things side by side rather than a grid.

    A signature block is a two-column table with a party heading at the top of
    each column, and the two columns are two separate passages that happen to
    be laid out beside each other. Read in document order it comes out
    interleaved: both headings, then both first lines, then both second lines,
    so one party's block swallows the other's contents and the first heading
    ends up with nothing under it.

    A definitions table is also two columns and must not be transposed, since
    term and meaning belong on the same line. The heading is what tells them
    apart: a signature column is headed, a definition row is not.
    """
    if len(rows) < 2 or any(len(row) != 2 for row in rows):
        return False

    heads = ["".join(cell.itertext()).strip() for cell in rows[0]]
    if not all(heads):
        return False
    return all(
        head.endswith(":") or (head.isupper() and len(head.split()) <= 4) for head in heads
    )


def _table_paragraphs(table) -> list:
    """Every paragraph in a table, in an order that keeps a passage together.

    Column by column where the table is two passages side by side, row by row
    otherwise, which is what a grid means.
    """
    rows = [
        [cell for cell in row.findall(f"{WORD_NS}tc")]
        for row in table.findall(f"{WORD_NS}tr")
    ]
    rows = [row for row in rows if row]
    if not rows:
        return []

    if _looks_like_parallel_blocks(rows):
        ordered = []
        for column in range(len(rows[0])):
            for row in rows:
                if column < len(row):
                    ordered.extend(row[column].iter(f"{WORD_NS}p"))
        return ordered

    return list(table.iter(f"{WORD_NS}p"))


def propose_category(heading: str, body: str) -> tuple[str | None, float]:
    """Map a candidate to a library category on the heading first.

    A hit in the heading is worth more than a hit in the body, because a body
    mention is as often a cross-reference to another clause as it is the clause
    itself.
    """
    lowered_heading = heading.lower()
    for category, hints in CATEGORY_HINTS:
        if any(hint in lowered_heading for hint in hints):
            return category, 0.9

    lowered_body = body.lower()[:600]
    for category, hints in CATEGORY_HINTS:
        if any(hint in lowered_body for hint in hints):
            return category, 0.55

    return None, 0.2


def extract(data: bytes) -> tuple[list[CandidateClause], dict]:
    """Split a Word file into candidate clauses with the numbers Word displays.

    The split follows the document's own structure: Word's automatic numbering
    is computed from numbering.xml, and the title, parties, recitals and
    execution blocks are kept apart from the numbered clauses, so they are
    never given a clause number of their own.
    """
    from app.services import docx_structure

    structure = docx_structure.read(data)
    if not structure.paragraphs:
        raise NotADocx("That Word file has no readable paragraphs.")

    candidates: list[CandidateClause] = []
    for block in docx_structure.blocks(structure, provenance="template_text", spans=True):
        category, confidence = (
            propose_category(block["heading"], block["text"])
            if block["role"] == "clause"
            else (None, 0.2)
        )
        candidates.append(
            CandidateClause(
                number=block["number"],
                heading=block["heading"] or block["role"].title(),
                text=block["text"],
                proposed_category=category,
                first_paragraph=block["first"],
                last_paragraph=block["last"],
                confidence=confidence,
                role=block["role"],
            )
        )

    provenance = {
        "source_hash": hashlib.sha256(data).hexdigest(),
        "paragraph_count": len(structure.paragraphs),
        "candidate_count": len(candidates),
        "method": "Word numbering and structural roles",
        "missing_numbering": structure.missing_lists,
    }
    return candidates, provenance


def read_blocks(data: bytes) -> list[dict]:
    """The document as blocks, in the shape review reads.

    Counterparty paper arrives as a file and has to become something the
    playbook comparison can walk clause by clause. The split is the same
    structure reader used for a template import and for generation, so the
    clause numbers on screen are the ones Word shows.

    Every block is marked as counterparty text. That is the whole point of
    keeping it apart from a generated document: nothing here came from an
    approved clause, and nothing here may be presented as house position.
    """
    from app.services import docx_structure

    structure = docx_structure.read(data)
    if not structure.paragraphs:
        raise NotADocx("That Word file has no readable paragraphs.")
    return docx_structure.blocks(structure, provenance="counterparty", key_prefix="cp")

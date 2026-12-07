"""Word structure: clause numbers as Word displays them, and what each paragraph is.

Most of the team's templates number their clauses with Word's automatic
numbering, which lives in word/numbering.xml and not in the paragraph text. A
reader that only looks at text sees "Confidentiality" where the person reading
the document sees "8. Confidentiality", and then invents a number of its own.
This module computes the number Word shows, from the list definitions, the
paragraph's own numbering properties and the numbering its style carries, so
the platform's "7.2" is Word's "7.2".

Each paragraph is also given a role: title, parties, recitals, definitions,
clause, schedule, signature or body. Only clauses carry clause numbers. A title,
a party label, a recital and a signature line are never numbered by the
platform, whatever their formatting looks like.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO

from lxml import etree

from app.services import docx_import, placeholders

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
MAX_PART_BYTES = 64 * 1024 * 1024
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

DECIMAL = re.compile(r"^\d{1,3}(?:\.\d{1,3})*$")
LABEL_DECIMAL = re.compile(r"(\d{1,3}(?:\.\d{1,3})*)")
TYPED_DECIMAL = re.compile(r"^(\d{1,2}(?:\.\d{1,3})*)(\.?\)?)\s+(\S.*)$", re.S)
TYPED_ITEM = re.compile(r"^(\(?(?:[a-zA-Z]|[ivxIVX]{1,5})[.)])\s+(\S.*)$", re.S)
FILLER = re.compile(r"^[\s_☐☑☒.:-]*$")
ARTICLE = re.compile(
    r"^(article|section|clause)\s+([IVXLC]{1,6}|\d{1,3}(?:\.\d{1,3})*|[A-Z])\b[.:)\u2013\u2014-]*\s*(.*)$",
    re.I | re.S,
)
RUN_IN = re.compile(r"^([A-Z][^.\n]{1,70}?)\.\s+(\S.*)$", re.S)
SMALL_WORDS = {"and", "or", "of", "the", "to", "in", "for", "on", "a", "an", "by", "with"}

PARTY_START = re.compile(
    r"^(?:by and )?between\b[\s:]*$|^(?:the )?parties\b[\s:]*$|"
    r"^this\b.{0,200}?\b(?:is made|is entered|made and entered|entered into|is dated|dated)\b|"
    r"^(?:made|dated)\b.{0,60}\bbetween\b",
    re.I | re.S,
)
RECITAL_START = re.compile(r"^(?:whereas|recitals?|background|preamble)\b", re.I)
OPERATIVE_START = re.compile(
    r"^(?:now,?\s+(?:therefore|it is|this agreement)|it is (?:hereby )?agreed|"
    r"the parties (?:hereby )?agree|in consideration of|agreed terms\b|operative provisions\b)",
    re.I,
)
SIGNATURE_START = re.compile(
    r"^(?:in witness whereof|as witness|signed\b|executed\b|for and on behalf of|"
    r"signatures?\b|execution\b|signature page\b)",
    re.I,
)
SIGNATURE_LINE = re.compile(r"_{5,}|^\s*signature\s*:", re.I | re.M)
SCHEDULE_HEADING = re.compile(
    r"^(schedule|annex|annexure|appendix|exhibit)\b\.?\s*([A-Z]|\d{1,2}|[IVX]{1,5})?\b", re.I
)
DEFINITION = re.compile(
    r"^[\s(]*[\"“‘']([A-Z][^\"”’']{1,60})[\"”’']\s*"
    r"(?:\([^)]{0,60}\)\s*)?(?:means|shall mean|includes|refers to|has the meaning)\b"
    r"|^[\"“‘']([A-Z][^\"”’']{1,60})[\"”’']\s*$"
)

ROLES = ("title", "parties", "recitals", "definitions", "clause", "schedule", "signature", "body")
NUMBERED_ROLES = {"clause", "definitions"}


@dataclass
class Level:
    start: int = 1
    fmt: str = "decimal"
    text: str = ""
    restart: int | None = None
    legal: bool = False
    style: str = ""


@dataclass
class Para:
    index: int
    text: str
    body: str
    style: str
    bold: bool
    label: str = ""
    number: str = ""
    kind: str = ""
    source: str = ""
    level: int = 0
    list_id: str = ""
    in_table: bool = False
    role: str = "body"

    @property
    def decimal(self) -> bool:
        return self.kind == "decimal"

    def heading_like(self) -> bool:
        words = self.body.split()
        if not words or len(words) > 14:
            return False
        if self.style.startswith(("heading", "title")):
            return True
        letters = [c for c in self.body if c.isalpha()]
        if letters and all(c.isupper() for c in letters) and len(words) <= 12:
            return True
        return self.bold and len(words) <= 10 and not FILLER.match(self.body)

    def line(self) -> str:
        if self.kind == "bullet":
            return f"• {self.body}"
        if self.label and self.source == "word":
            return f"{self.label} {self.body}"
        return self.text


@dataclass
class Structure:
    paragraphs: list[Para]
    missing_lists: list[str] = field(default_factory=list)

    def numbered(self) -> list[str]:
        return [p.number for p in self.paragraphs if p.decimal and p.role in NUMBERED_ROLES]

    def schedules(self) -> list[str]:
        labels = []
        for p in self.paragraphs:
            if p.role == "schedule" and p.heading_like():
                match = SCHEDULE_HEADING.match(p.body)
                if match and match.group(2):
                    labels.append(match.group(2).upper())
        return labels


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


def _val(node, tag: str, default: str | None = None) -> str | None:
    if node is None:
        return default
    child = node.find(W + tag)
    if child is None:
        return default
    return child.get(W + "val", default)


def _level(node) -> Level:
    legal = node.find(W + "isLgl")
    restart = _val(node, "lvlRestart")
    return Level(
        start=_int(_val(node, "start"), 1),
        fmt=_val(node, "numFmt", "decimal") or "decimal",
        text=_val(node, "lvlText", "") or "",
        restart=_int(restart, 0) if restart is not None else None,
        legal=legal is not None and legal.get(W + "val") not in ("0", "false"),
        style=_val(node, "pStyle", "") or "",
    )


ROMAN = (
    (1000, "m"),
    (900, "cm"),
    (500, "d"),
    (400, "cd"),
    (100, "c"),
    (90, "xc"),
    (50, "l"),
    (40, "xl"),
    (10, "x"),
    (9, "ix"),
    (5, "v"),
    (4, "iv"),
    (1, "i"),
)


def _roman(value: int) -> str:
    out = []
    for amount, numeral in ROMAN:
        while value >= amount:
            out.append(numeral)
            value -= amount
    return "".join(out)


def format_number(value: int, fmt: str) -> str:
    if fmt == "none":
        return ""
    if fmt == "decimalZero":
        return f"{value:02d}"
    if fmt in ("lowerLetter", "upperLetter"):
        letter = chr(ord("a") + (max(value, 1) - 1) % 26) * ((max(value, 1) - 1) // 26 + 1)
        return letter.upper() if fmt == "upperLetter" else letter
    if fmt in ("lowerRoman", "upperRoman"):
        numeral = _roman(max(value, 1))
        return numeral.upper() if fmt == "upperRoman" else numeral
    return str(value)


class Numbering:
    """Word's list counters, advanced paragraph by paragraph in document order."""

    def __init__(self, numbering, styles) -> None:
        self.abstract: dict[str, tuple[dict[int, Level], str | None]] = {}
        self.nums: dict[str, tuple[str, dict[int, Level], dict[int, int]]] = {}
        self.styles: dict[str, dict] = {}
        self.missing: list[str] = []
        self.counters: dict[str, list[int | None]] = {}
        self.primed: dict[str, dict[int, int]] = {}
        self.started: set[str] = set()

        if numbering is not None:
            for node in numbering.findall(W + "abstractNum"):
                levels = {
                    _int(lvl.get(W + "ilvl"), 0): _level(lvl) for lvl in node.findall(W + "lvl")
                }
                self.abstract[node.get(W + "abstractNumId", "")] = (
                    levels,
                    _val(node, "numStyleLink"),
                )
            for node in numbering.findall(W + "num"):
                overrides: dict[int, Level] = {}
                starts: dict[int, int] = {}
                for override in node.findall(W + "lvlOverride"):
                    ilvl = _int(override.get(W + "ilvl"), 0)
                    start = _val(override, "startOverride")
                    if start is not None:
                        starts[ilvl] = _int(start, 1)
                    lvl = override.find(W + "lvl")
                    if lvl is not None:
                        overrides[ilvl] = _level(lvl)
                self.nums[node.get(W + "numId", "")] = (
                    _val(node, "abstractNumId", "") or "",
                    overrides,
                    starts,
                )

        if styles is not None:
            for node in styles.findall(W + "style"):
                ppr = node.find(W + "pPr")
                numpr = ppr.find(W + "numPr") if ppr is not None else None
                self.styles[node.get(W + "styleId", "")] = {
                    "name": (_val(node, "name", "") or "").lower(),
                    "based": _val(node, "basedOn"),
                    "num": _val(numpr, "numId"),
                    "ilvl": _val(numpr, "ilvl"),
                }

    def style_name(self, style_id: str) -> str:
        entry = self.styles.get(style_id)
        return entry["name"] if entry else style_id.lower()

    def _style_numbering(self, style_id: str) -> tuple[str | None, str | None]:
        num = ilvl = None
        current, seen = style_id, set()
        while current and current not in seen and current in self.styles:
            seen.add(current)
            entry = self.styles[current]
            num = num or entry["num"]
            ilvl = ilvl if ilvl is not None else entry["ilvl"]
            if num is not None and ilvl is not None:
                break
            current = entry["based"]
        return num, ilvl

    def _levels(self, abstract_id: str, depth: int = 0) -> dict[int, Level]:
        levels, link = self.abstract.get(abstract_id, ({}, None))
        if link and depth < 4:
            num, _ = self._style_numbering(link)
            target = self.nums.get(num or "")
            if target and target[0] != abstract_id:
                return self._levels(target[0], depth + 1)
        return levels

    def resolve(self, numpr, style_id: str) -> tuple[str, int] | None:
        num = _val(numpr, "numId") if numpr is not None else None
        ilvl = _val(numpr, "ilvl") if numpr is not None else None
        if num is None or ilvl is None:
            style_num, style_ilvl = self._style_numbering(style_id)
            num = num if num is not None else style_num
            if ilvl is None and style_ilvl is not None:
                ilvl = style_ilvl
            if ilvl is None and num is not None and num in self.nums:
                levels = self._levels(self.nums[num][0])
                ilvl = next((str(k) for k, lvl in levels.items() if lvl.style == style_id), "0")
        if num is None or num == "0":
            return None
        return num, _int(ilvl, 0)

    def advance(self, num: str, ilvl: int) -> tuple[str, str] | None:
        """The label Word shows for the next paragraph in list ``num`` at ``ilvl``."""
        if num not in self.nums:
            if num not in self.missing:
                self.missing.append(num)
            return None
        abstract_id, overrides, starts = self.nums[num]
        levels = {**self._levels(abstract_id), **overrides}
        key = f"n{num}" if starts else f"a{abstract_id}"
        state = self.counters.setdefault(key, [None] * 9)
        primed = self.primed.setdefault(key, {})
        if starts and num not in self.started:
            self.started.add(num)
            for lvl, value in starts.items():
                if 0 <= lvl < 9:
                    state[lvl] = None
                    primed[lvl] = value

        ilvl = min(max(ilvl, 0), 8)
        current = levels.get(ilvl, Level())
        for shallower in range(ilvl):
            if state[shallower] is None:
                state[shallower] = primed.pop(shallower, levels.get(shallower, Level()).start)
        if state[ilvl] is None:
            state[ilvl] = primed.pop(ilvl, current.start)
        else:
            state[ilvl] += 1
        for deeper in range(ilvl + 1, 9):
            rule = levels.get(deeper, Level()).restart
            if rule is None or (rule > 0 and ilvl < rule):
                state[deeper] = None

        if current.fmt == "bullet":
            return "", "bullet"

        def value_of(match: re.Match[str]) -> str:
            level = int(match.group(1)) - 1
            spec = levels.get(level, Level())
            value = state[level]
            if value is None:
                value = primed.get(level, spec.start)
            return format_number(value, "decimal" if current.legal else spec.fmt)

        return re.sub(r"%([1-9])", value_of, current.text).strip(), current.fmt


def _normalise_label(label: str) -> tuple[str, str]:
    cleaned = label.strip().rstrip(".:").strip()
    lowered = cleaned.lower()
    if SCHEDULE_HEADING.match(cleaned):
        return cleaned, "schedule"
    bare = cleaned.strip("()").rstrip(".)").strip()
    if DECIMAL.fullmatch(bare):
        return bare, "decimal"
    if lowered.startswith(("clause", "article", "section", "part")):
        found = LABEL_DECIMAL.search(cleaned)
        if found:
            return found.group(1), "decimal"
    return bare, "item" if bare else ""


def _bold(node) -> bool:
    runs = [
        run
        for run in node.iter(W + "r")
        if "".join(t.text or "" for t in run.iter(W + "t")).strip()
    ]
    if not runs:
        return False
    for run in runs:
        bold = run.find(f"{W}rPr/{W}b")
        if bold is None or bold.get(W + "val") in {"0", "false"}:
            return False
    return True


def run_in_heading(body: str) -> tuple[str, str] | None:
    """A short title that runs on into its clause, as in "Exclusions. Information is"."""
    match = RUN_IN.match(body)
    if match is None:
        return None
    title, rest = match.group(1).strip(), match.group(2).strip()
    words = title.split()
    if not words or len(words) > 6:
        return None
    if title.isupper() or all(w[0].isupper() or w.lower() in SMALL_WORDS for w in words):
        return title, rest
    return None


def _typed(text: str, heading_style: bool = False) -> tuple[str, str, str, str] | None:
    article = ARTICLE.match(text)
    if article and len(article.group(3).split()) <= 12:
        keyword, numeral, rest = article.groups()
        label = f"{keyword.title()} {numeral.upper()}"
        if DECIMAL.fullmatch(numeral):
            return label, numeral, "decimal", rest.strip() or label
        return label, numeral.upper(), "article", rest.strip() or label
    match = TYPED_DECIMAL.match(text)
    if match:
        number, mark, rest = match.groups()
        words = rest.split()
        short = len(words) <= 12
        if "." in number or mark or (short and (rest.isupper() or heading_style)):
            return f"{number}{mark}", number, "decimal", rest.strip()
    match = TYPED_ITEM.match(text)
    if match:
        label, rest = match.groups()
        return label, label.strip("().").strip(), "item", rest.strip()
    return None


def open_docx(data: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise docx_import.NotADocx(
            "That file could not be read as a Word document. Save it as .docx and try again."
        ) from exc


def read_part(archive: zipfile.ZipFile, name: str):
    try:
        entry = archive.getinfo(name)
    except KeyError:
        return None
    if entry.file_size > MAX_PART_BYTES:
        raise docx_import.NotADocx(f"{name} expands past the 64 MB limit and has not been read.")
    xml = archive.read(name)
    docx_import.refuse_declarations(xml)
    try:
        return etree.fromstring(xml, PARSER)
    except etree.XMLSyntaxError as exc:
        raise docx_import.NotADocx(f"{name} in that Word file could not be parsed.") from exc


def body_paragraphs(root) -> list:
    """Every paragraph of the body in document order, the order Word numbers them in."""
    body = root.find(W + "body")
    return list((body if body is not None else root).iter(W + "p"))


def _reading_order(root) -> list:
    """Paragraphs in the order a person reads them: a two-column signature table by column."""
    body = root.find(W + "body")
    ordered: list = []
    for node in body if body is not None else root:
        if node.tag == W + "tbl":
            ordered.extend(docx_import._table_paragraphs(node))
        elif isinstance(node.tag, str):
            ordered.extend(node.iter(W + "p"))
    return ordered


def read(data: bytes, skip: set[int] | None = None) -> Structure:
    """The body's paragraphs with Word's numbers and a role each.

    ``skip`` holds paragraph indexes to treat as absent, so a template can be
    numbered as it would read with its omitted paragraphs taken out.
    """
    with open_docx(data) as archive:
        root = read_part(archive, "word/document.xml")
        if root is None:
            raise docx_import.NotADocx("That file has no Word document body.")
        numbering = Numbering(
            read_part(archive, "word/numbering.xml"), read_part(archive, "word/styles.xml")
        )
    return structure_of(root, numbering, skip or set())


def structure_of(root, numbering: Numbering, skip: set[int]) -> Structure:
    every = body_paragraphs(root)
    index_of = {node: position for position, node in enumerate(every, start=1)}
    built: dict[int, Para] = {}

    for node, index in index_of.items():
        if index in skip:
            continue
        if next(node.iterancestors(W + "p"), None) is not None:
            continue
        ppr = node.find(W + "pPr")
        style_id = _val(ppr, "pStyle", "") or ""
        numpr = ppr.find(W + "numPr") if ppr is not None else None
        text = docx_import.paragraph_text(node)
        para = Para(
            index=index,
            text=text,
            body=text,
            style=numbering.style_name(style_id),
            bold=_bold(node),
            in_table=next(node.iterancestors(W + "tbl"), None) is not None,
        )
        resolved = numbering.resolve(numpr, style_id)
        if resolved is not None:
            advanced = numbering.advance(*resolved)
            para.list_id = f"{resolved[0]}:{resolved[1]}"
            para.level = resolved[1]
            if advanced is not None and text:
                label, fmt = advanced
                para.source = "word"
                if fmt == "bullet":
                    para.kind = "bullet"
                elif label:
                    para.label = label
                    para.number, para.kind = _normalise_label(label)
        if not para.kind and text:
            typed = _typed(text, para.style.startswith("heading"))
            if typed:
                para.label, para.number, para.kind, para.body = typed
                para.source = "typed"
                para.level = para.number.count(".") if para.kind == "decimal" else 0
        if text:
            built[index] = para

    ordered = [
        built[index_of[node]] for node in _reading_order(root) if index_of.get(node) in built
    ]
    assign_roles(ordered)
    return Structure(ordered, list(numbering.missing))


def _is_schedule_heading(p: Para) -> bool:
    if p.kind == "schedule":
        return True
    if p.decimal or not SCHEDULE_HEADING.match(p.body):
        return False
    short = len(p.body.split()) <= 6 and not p.body.rstrip().endswith(".")
    return p.heading_like() or short


def _starts_signature(p: Para) -> bool:
    if p.decimal:
        return False
    return bool(SIGNATURE_START.match(p.body)) or bool(SIGNATURE_LINE.search(p.text))


def assign_roles(paragraphs: list[Para]) -> None:
    state = "title"
    recital_list = ""
    for p in paragraphs:
        body = p.body.strip()
        if state in ("title", "parties", "recitals") and OPERATIVE_START.match(body):
            p.role = "recitals" if state == "recitals" else "parties"
            state = "operative"
            continue
        if state in ("title", "parties", "recitals") and p.decimal and p.heading_like():
            state = "operative"
        if state == "title":
            if PARTY_START.match(body):
                p.role, state = "parties", "parties"
                continue
            if RECITAL_START.match(body):
                p.role, state = "recitals", "recitals"
                continue
            if p.decimal or p.kind == "article" or (p.kind and run_in_heading(body)):
                state = "operative"
            elif len(body.split()) <= 15 or p.heading_like():
                p.role = "title"
                continue
            else:
                p.role, state = "parties", "parties"
                continue
        if state == "parties":
            if RECITAL_START.match(body):
                p.role, state = "recitals", "recitals"
                continue
            if not (p.decimal and p.heading_like()):
                p.role = "parties"
                continue
            state = "operative"
        if state == "recitals":
            if p.list_id and not recital_list:
                recital_list = p.list_id
            if not p.heading_like() or (p.list_id and p.list_id == recital_list):
                p.role = "recitals"
                continue
            state = "operative"
        if state in ("operative", "signature", "schedule") and _is_schedule_heading(p):
            p.role, state = "schedule", "schedule"
            continue
        if state in ("operative", "schedule") and _starts_signature(p):
            p.role, state = "signature", "signature"
            continue
        if state == "signature":
            p.role = "signature"
            continue
        if state == "schedule":
            p.role = "schedule"
            continue
        if DEFINITION.match(body):
            p.role = "definitions"
        elif p.kind in ("decimal", "item", "article") or p.heading_like():
            p.role = "clause"
        else:
            p.role = "body"


def _clause_start(p: Para, top: int | None) -> bool:
    if p.in_table:
        return False
    if p.decimal and p.role in NUMBERED_ROLES:
        return top is not None and p.number.count(".") + 1 == top
    if p.role != "clause":
        return False
    if p.kind == "article":
        return True
    if p.kind == "item" and p.source == "typed" and p.number.isupper():
        return run_in_heading(p.body) is not None
    return not p.kind and p.heading_like()


def blocks(
    structure: Structure,
    *,
    provenance: str,
    source_reference: str | None = None,
    key_prefix: str = "b",
    spans: bool = False,
) -> list[dict]:
    """The paragraphs grouped the way the in-app view and the checks read them.

    One block for the title, the parties, the recitals and each execution block,
    and one per top-level clause or schedule. Sub-clauses stay inside their
    clause with the label Word shows.
    """
    depths = [
        p.number.count(".") + 1
        for p in structure.paragraphs
        if p.decimal and p.role in NUMBERED_ROLES
    ]
    top = min(depths) if depths else None
    out: list[dict] = []
    current: dict | None = None

    def close() -> None:
        if current is not None:
            current["text"] = "\n\n".join(current.pop("lines")).strip()
            if not spans:
                current.pop("first")
                current.pop("last")
            out.append(current)

    for p in structure.paragraphs:
        grouped = p.role in ("title", "parties", "recitals", "signature")
        starts = (
            current is None
            or (grouped and current["role"] != p.role)
            or (not grouped and current["role"] in ("title", "parties", "recitals", "signature"))
            or (p.role == "schedule" and _is_schedule_heading(p))
            or (p.role != "schedule" and _clause_start(p, top))
        )
        if starts:
            close()
            role = (
                p.role
                if p.role in ("title", "parties", "recitals", "signature", "schedule")
                else "clause"
            )
            number = ""
            heading = ""
            lines: list[str] = []
            if role == "title":
                heading = p.body
            elif role == "parties":
                heading = "Parties"
                lines.append(p.line())
            elif role == "recitals":
                heading = "Recitals"
                lines.append(p.line())
            elif role == "signature":
                heading = "Execution"
                lines.append(p.line())
            elif role == "schedule":
                match = SCHEDULE_HEADING.match(p.body)
                if match and match.group(2) and _is_schedule_heading(p):
                    number = f"{match.group(1).title()} {match.group(2).upper()}"
                    heading = p.body[match.end() :].strip(" :.-–—\n") or p.body
                elif p.heading_like():
                    heading = p.body
                else:
                    lines.append(p.line())
            else:
                number = p.number if p.decimal or p.kind in ("article", "item") else ""
                run_in = run_in_heading(p.body) if p.kind else None
                if p.heading_like() or p.kind == "article":
                    heading = p.body.rstrip(":.").strip()
                elif run_in:
                    heading, rest = run_in
                    lines.append(rest)
                else:
                    lines.append(p.body)
            current = {
                "key": f"{key_prefix}{len(out) + 1}",
                "number": number,
                "heading": heading,
                "lines": lines,
                "role": role,
                "provenance": "signature_block"
                if role == "signature" and provenance != "counterparty"
                else provenance,
                "source_reference": source_reference,
                "novel": False,
                "first": p.index,
                "last": p.index,
            }
            continue
        current["lines"].append(p.line())
        current["last"] = p.index
    close()
    return out


def signature_paragraphs(structure: Structure) -> set[int]:
    return {
        p.index
        for p in structure.paragraphs
        if p.role == "signature" or placeholders.is_signature_block(p.text)
    }

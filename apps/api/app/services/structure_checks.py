"""Clause numbering and reference checks, release blockers 6 and 8.

Read from the document's structure, not from its words: the numbers are the
ones Word displays, and only paragraphs that are clauses are counted, so a
title, a party label, a recital or a signature line is never mistaken for a
clause that has lost its number.

Numbering and reference failures block approval and signature. A defined term
that is used but never defined is a warning only, because telling a defined
term from an ordinary capitalised phrase is a judgement the checks cannot make.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from app.services.checks import CheckResult, Clause, run_all
from app.services.docx_structure import DECIMAL, SCHEDULE_HEADING, Structure

REFERENCE = re.compile(
    r"\b(clauses?|sub-clauses?|sections?|paragraphs?|articles?)\s+(\d{1,2}(?:\.\d{1,3})*)\b(?!\.\d)",
    re.I,
)
EXTERNAL = re.compile(
    r"\s*(?:\([a-z0-9]{1,4}\)\s*)?of\s+(?:the\s+)?(?:[A-Z][\w,&()\-]*\s+){0,8}?"
    r"(?:Act|Acts|Law|Laws|Regulations?|Decree|Constitution|Code|Rules|Convention|Treaty|"
    r"Policy|Guidelines|Framework|Standard)\b"
)
SCHEDULE_REFERENCE = re.compile(
    r"\b(Schedule|Annex|Annexure|Appendix|Exhibit)\s+([A-Z]|\d{1,2}|[IVX]{1,5})\b"
)
TYPED_LINE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,3})+)\.?\s", re.M)


@dataclass
class Item:
    number: str
    role: str
    text: str
    heading: bool = False
    in_table: bool = False
    capitals: bool = False


def items_from_structure(structure: Structure) -> tuple[list[Item], list[str]]:
    items = [
        Item(
            number=p.number if p.decimal else "",
            role=p.role,
            text=p.text,
            heading=p.heading_like() and not p.kind,
            in_table=p.in_table,
            capitals=_capitals(p.body),
        )
        for p in structure.paragraphs
    ]
    return items, structure.schedules()


def items_from_blocks(blocks: list[dict]) -> tuple[list[Item], list[str]]:
    items: list[Item] = []
    schedules: list[str] = []
    for block in blocks:
        role = block.get("role") or ("clause" if block.get("number") else "body")
        number = str(block.get("number") or "").strip().rstrip(".")
        heading = block.get("heading") or ""
        text = block.get("text") or ""
        if role == "schedule":
            match = SCHEDULE_HEADING.match(number or heading)
            if match and match.group(2):
                schedules.append(match.group(2).upper())
            items.append(Item("", role, f"{heading}\n{text}"))
            continue
        items.append(
            Item(
                number if DECIMAL.fullmatch(number) else "",
                role,
                f"{heading}\n{text}",
                heading=bool(heading) and not number,
                capitals=_capitals(heading),
            )
        )
        for match in TYPED_LINE.finditer(text):
            items.append(Item(match.group(1), role, ""))
    return items, schedules


def _capitals(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _parts(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split("."))


def check_unique(items: list[Item]) -> CheckResult:
    counts = Counter(i.number for i in items if i.number and i.role in ("clause", "definitions"))
    duplicates = sorted((n for n, c in counts.items() if c > 1), key=_parts)
    return CheckResult(
        "numbering_unique",
        not duplicates,
        "Every clause number appears once."
        if not duplicates
        else "The same clause number appears more than once.",
        [f"Clause {n} appears {counts[n]} times." for n in duplicates],
        blocking=True,
    )


def check_sequence(items: list[Item]) -> CheckResult:
    numbers = [i.number for i in items if i.number and i.role in ("clause", "definitions")]
    problems: list[str] = []
    if numbers:
        top = min(len(_parts(n)) for n in numbers)
        last_child: dict[tuple[int, ...], int] = {}
        path: tuple[int, ...] = ()
        previous = ""
        seen: set[str] = set()
        for number in numbers:
            parts = _parts(number)
            parent, value = parts[:-1], parts[-1]
            if number in seen:
                previous, path = number, parts
                continue
            seen.add(number)
            if len(parts) > top and path[: len(parent)] != parent:
                above = ".".join(map(str, path[: len(parent)])) or previous
                problems.append(
                    f"Clause {number} sits under clause {above}, not under its own parent."
                )
            else:
                expected = last_child.get(parent, 0) + 1
                if value > expected:
                    gap = ".".join(map(str, (*parent, expected)))
                    after = previous or "the start"
                    problems.append(
                        f"Clause {number} follows {after}; clause {gap} is missing."
                        if value == expected + 1
                        else f"Clause {number} follows {after}; clauses from {gap} are missing."
                    )
                elif value < expected:
                    problems.append(
                        f"Clause {number} comes after clause {previous}, out of sequence."
                    )
            last_child[parent] = max(value, last_child.get(parent, 0))
            path, previous = parts, number
    return CheckResult(
        "numbering_in_sequence",
        not problems,
        "Clause numbers run in order with no gaps."
        if not problems
        else "Clause numbers skip or run out of order.",
        problems,
        blocking=True,
    )


def check_complete(items: list[Item]) -> CheckResult:
    """An unnumbered clause heading between numbered clause headings has lost its number."""
    body = [i for i in items if i.role in ("clause", "definitions") and not i.in_table]
    tops = [i for i in body if i.number]
    if not tops:
        return CheckResult(
            "clause_numbering_complete", True, "No numbered clauses to compare.", [], blocking=True
        )
    depth = min(len(_parts(i.number)) for i in tops)
    numbered_heads = [i for i in tops if len(_parts(i.number)) == depth]
    capitals = sum(1 for i in numbered_heads if i.capitals) * 2 >= len(numbered_heads)
    problems: list[str] = []
    previous = ""
    for position, item in enumerate(body):
        if item.number and len(_parts(item.number)) == depth:
            previous = item.number
            continue
        if item.number or not item.heading or not previous:
            continue
        if capitals and not item.capitals:
            continue
        following = next(
            (i.number for i in body[position + 1 :] if i.number and len(_parts(i.number)) == depth),
            None,
        )
        if following:
            title = " ".join(item.text.split())[:80]
            problems.append(
                f"“{title}” sits between clause {previous} and clause {following} "
                "and has no number."
            )
    return CheckResult(
        "clause_numbering_complete",
        not problems,
        "Every clause heading carries a number."
        if not problems
        else "A clause heading between numbered clauses has no number.",
        problems,
        blocking=True,
    )


def check_references(items: list[Item], schedules: list[str]) -> list[CheckResult]:
    numbers = {i.number for i in items if i.number}
    labels = set(schedules)
    broken: list[str] = []
    missing_schedules: list[str] = []
    for item in items:
        where = f"clause {item.number}" if item.number else _where(item)
        for match in REFERENCE.finditer(item.text):
            if EXTERNAL.match(item.text, match.end()):
                continue
            target = match.group(2)
            if target not in numbers:
                broken.append(
                    f"{match.group(0)}, in {where}, points at no clause in this document."
                )
        for match in SCHEDULE_REFERENCE.finditer(item.text):
            if item.role == "schedule" and match.start() == 0:
                continue
            if match.group(2).upper() not in labels:
                missing_schedules.append(
                    f"{match.group(0)}, in {where}, is not a schedule in this document."
                )
    return [
        CheckResult(
            "cross_references_resolve",
            not broken,
            "Every clause reference points at a clause in this document."
            if not broken
            else "Clause references point at clauses that do not exist.",
            sorted(set(broken), key=broken.index),
            blocking=True,
        ),
        CheckResult(
            "schedule_references_resolve",
            not missing_schedules,
            "Every schedule reference points at a schedule in this document."
            if not missing_schedules
            else "Schedule references point at schedules that are not in the document.",
            sorted(set(missing_schedules), key=missing_schedules.index),
            blocking=True,
        ),
    ]


def _where(item: Item) -> str:
    names = {
        "title": "the title",
        "parties": "the parties",
        "recitals": "the recitals",
        "signature": "the execution block",
        "schedule": "a schedule",
    }
    return names.get(item.role, "the text")


def run(items: list[Item], schedules: list[str]) -> list[CheckResult]:
    return [
        check_unique(items),
        check_sequence(items),
        check_complete(items),
        *check_references(items, schedules),
    ]


def blocking_failures(checks: list[dict] | None) -> list[str]:
    """Stored check results that stop approval and signature."""
    found: list[str] = []
    for check in checks or []:
        if check.get("passed") or not check.get("blocking"):
            continue
        items = check.get("items") or [check.get("detail", "")]
        found.extend(items)
    return found


SUPERSEDED = {"numbering_unique", "cross_references_resolve"}


def run_document(
    items: list[Item], schedules: list[str], expected_parties: list[str] | None = None
) -> list[CheckResult]:
    """The consistency checks with numbering and references read from structure."""
    clauses = [
        Clause(
            number=i.number,
            heading="signature block" if i.role == "signature" else "",
            text=i.text,
        )
        for i in items
        if i.text
    ]
    general = [c for c in run_all(clauses, expected_parties) if c.name not in SUPERSEDED]
    return [*run(items, schedules), *general]


def for_blocks(blocks: list[dict], expected_parties: list[str] | None = None) -> list[CheckResult]:
    items, schedules = items_from_blocks(blocks)
    return run_document(items, schedules, expected_parties)

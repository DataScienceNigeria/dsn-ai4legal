"""Copy check for item 38. Standard library only.

Scans web sources for release placeholder text and internal terms that must
not reach ordinary pages, and portal and consultant pages for technical
terms. Exit 1 with a file:line list when hits are found. A line containing
"copy-check: allow" is skipped.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

RELEASE_TERMS = [
    "TODO",
    "TBC",
    "remove this line",
    "Placeholder Ready",
    "internal only",
    ">undefined<",
    ">null<",
    "{{",
    "[[",
    "novel clause",
    "bound hash",
    "object lock",
    "unnamed model",
    "assembled mechanically",
    "institutional memory",
    "quietly replaced",
]

PORTAL_TERMS = [
    "hash",
    "digest",
    "model",
    "playbook",
    "risk rating",
    "fallback position",
]


def _strip_comments(lines: list[str]) -> list[str]:
    out: list[str] = []
    in_block = False
    for line in lines:
        buf: list[str] = []
        i = 0
        while i < len(line):
            if in_block:
                end = line.find("*/", i)
                if end == -1:
                    i = len(line)
                    break
                in_block = False
                i = end + 2
                continue
            if line.startswith("/*", i):
                in_block = True
                i += 2
                continue
            if line.startswith("//", i):
                break
            buf.append(line[i])
            i += 1
        out.append("".join(buf))
    return out


def scan(root: Path) -> list[str]:
    hits: list[str] = []
    src = root / "apps" / "web" / "src"
    if not src.exists():
        return [f"{src}:0: source folder not found"]
    tsx_files = sorted(src.rglob("*.tsx"))
    for path in tsx_files:
        rel = path.relative_to(root)
        text_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        stripped = _strip_comments(text_lines)
        in_portal = False
        try:
            rel_to_src = path.relative_to(src)
            parts = rel_to_src.parts
            in_portal = bool(parts) and parts[0] in ("portal", "consultant")
        except ValueError:
            in_portal = False
        for lineno, (raw, line) in enumerate(zip(text_lines, stripped, strict=True), start=1):
            if "copy-check: allow" in raw or "copy-check: allow" in line:
                continue
            lowered = line.lower()
            for term in RELEASE_TERMS:
                if term == "{{":
                    if re.search(r"\{\{\s*[A-Za-z0-9_]", line) and not re.search(r"=\s*\{\{", line):
                        hits.append(f"{rel}:{lineno}: {term}")
                    continue
                if term == "[[":
                    if re.search(r"\[\[\s*[A-Za-z0-9_]+", line):
                        hits.append(f"{rel}:{lineno}: {term}")
                    continue
                if term.lower() in lowered:
                    hits.append(f"{rel}:{lineno}: {term}")
            if in_portal:
                for term in PORTAL_TERMS:
                    if re.search(rf"\b{re.escape(term)}\b", lowered):
                        hits.append(f"{rel}:{lineno}: {term}")
    portal_dirs = [src / "portal", src / "consultant"]
    for base in portal_dirs:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.ts")):
            rel = path.relative_to(root)
            text_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            stripped = _strip_comments(text_lines)
            for lineno, (raw, line) in enumerate(zip(text_lines, stripped, strict=True), start=1):
                if "copy-check: allow" in raw:
                    continue
                lowered = line.lower()
                for term in PORTAL_TERMS:
                    if re.search(rf"\b{re.escape(term)}\b", lowered):
                        hits.append(f"{rel}:{lineno}: {term}")
    return hits


def main() -> int:
    if len(sys.argv) > 1:
        root = Path(sys.argv[1]).resolve()
    else:
        root = Path(__file__).resolve().parents[3]
    hits = scan(root)
    if hits:
        for hit in hits:
            print(hit)
        print(f"{len(hits)} copy issue(s) found.")
        return 1
    print("No copy issues found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

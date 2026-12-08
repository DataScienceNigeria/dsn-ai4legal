"""Substring search on user text, with LIKE wildcards taken literally."""

ESCAPE = "\\"


def contains(text: str) -> str:
    escaped = text.replace(ESCAPE, ESCAPE * 2).replace("%", r"\%").replace("_", r"\_")
    return f"%{escaped}%"

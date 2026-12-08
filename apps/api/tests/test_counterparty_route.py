"""Counterparty paper review route, blocker 22."""

import io
import zipfile

from app.services import counterparty_route as route
from app.services.hashing import file_hash


def _docx(*paragraphs: str) -> bytes:
    from docx import Document as Docx

    word = Docx()
    for paragraph in paragraphs:
        word.add_paragraph(paragraph)
    out = io.BytesIO()
    word.save(out)
    return out.getvalue()


def test_malformed_agent_output_is_refused_never_partly_stored():
    good = {
        "items": [
            {
                "position": 1,
                "outcome": "accepted",
                "location": "4",
                "their_text": None,
                "rationale": "Ours stands.",
            },
            {
                "position": 2,
                "outcome": "reworded",
                "location": "5",
                "their_text": "x",
                "rationale": "Changed.",
            },
        ]
    }
    items, error = route.parse_output(good, 2)
    assert error is None and [i.outcome for i in items] == ["accepted", "reworded"]

    assert route.parse_output({"items": good["items"][:1]}, 2)[0] is None
    assert route.parse_output({"items": [good["items"][0], good["items"][0]]}, 2)[0] is None
    bad_outcome = {"items": [{**good["items"][0], "outcome": "maybe"}, good["items"][1]]}
    assert route.parse_output(bad_outcome, 2)[0] is None
    assert route.parse_output("not json", 2)[0] is None


def test_revision_file_keeps_the_body_and_hashes_apart_from_their_paper():
    theirs = _docx("1. Liability", "Each party's liability is unlimited.")
    ours = route.revision_file(theirs, "DSN revision of their.docx")
    assert file_hash(ours) != file_hash(theirs)
    assert route._copy_text(ours) == route._copy_text(theirs)
    with zipfile.ZipFile(io.BytesIO(ours)) as archive:
        assert b"DSN revision of their.docx" in archive.read("docProps/core.xml")


def test_entity_declarations_in_their_file_are_not_expanded():
    theirs = _docx("Plain text.")
    source = zipfile.ZipFile(io.BytesIO(theirs))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == "word/document.xml":
                content = content.replace(
                    b"<w:document",
                    b'<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/hostname">]><w:document',
                    1,
                ).replace(b"Plain text.", b"Plain &x; text.")
            target.writestr(item, content)
    assert "Plain" in route._copy_text(buffer.getvalue())
    import socket

    assert socket.gethostname() not in route._copy_text(buffer.getvalue())

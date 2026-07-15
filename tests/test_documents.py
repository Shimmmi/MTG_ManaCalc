import io

from app.ingest.documents import extract_text_from_file


def test_extract_rtf():
    rtf = br"{\rtf1\ansi\deff0 {\fonttbl {\f0 Times;}}\f0\fs24 4 Lightning Bolt\par 20 Island\par}"
    text, err = extract_text_from_file("deck.rtf", rtf)
    assert err is None
    assert "Lightning Bolt" in text
    assert "Island" in text


def test_extract_docx():
    from docx import Document

    doc = Document()
    doc.add_paragraph("4 Counterspell")
    doc.add_paragraph("20 Island")
    buf = io.BytesIO()
    doc.save(buf)
    text, err = extract_text_from_file("deck.docx", buf.getvalue())
    assert err is None
    assert "Counterspell" in text


def test_unsupported_extension():
    text, err = extract_text_from_file("deck.xlsx", b"nope")
    assert text == ""
    assert err is not None

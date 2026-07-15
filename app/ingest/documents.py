from __future__ import annotations

import io
import re
import subprocess
import tempfile
from pathlib import Path


def extract_text_from_file(filename: str, data: bytes) -> tuple[str, str | None]:
    """Return (text, error). Best-effort for docx/pdf/rtf/doc."""
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".docx":
            return _extract_docx(data), None
        if suffix == ".pdf":
            return _extract_pdf(data), None
        if suffix == ".rtf":
            return _extract_rtf(data), None
        if suffix == ".doc":
            return _extract_doc(data)
        return "", f"Unsupported file type: {suffix or '(none)'}. Use .txt, .docx, .pdf, or .rtf."
    except Exception as exc:  # noqa: BLE001
        return "", f"Failed to parse {filename}: {exc}"


def _extract_docx(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            parts.append(text)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" ".join(cells))
    return "\n".join(parts)


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if text.strip():
            parts.append(text)
    joined = "\n".join(parts)
    if not joined.strip():
        raise ValueError(
            "PDF has no extractable text (likely a scan). Export as .txt or paste the list."
        )
    return joined


def _extract_rtf(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text

    raw = data.decode("utf-8", errors="replace")
    text = rtf_to_text(raw)
    # Normalize whitespace
    text = re.sub(r"\r\n?", "\n", text)
    return text


def _extract_doc(data: bytes) -> tuple[str, str | None]:
    """Try antiword or libreoffice; otherwise ask user to convert."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "deck.doc"
        path.write_bytes(data)

        for cmd in (
            ["antiword", str(path)],
            ["catdoc", str(path)],
        ):
            try:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout, None
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

        # LibreOffice convert to txt
        try:
            result = subprocess.run(
                [
                    "soffice",
                    "--headless",
                    "--convert-to",
                    "txt:Text",
                    "--outdir",
                    tmp,
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            out = Path(tmp) / "deck.txt"
            if out.exists():
                return out.read_text(encoding="utf-8", errors="replace"), None
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    return (
        "",
        "Cannot parse legacy .doc. Please re-save as .docx or .txt and upload again.",
    )

from __future__ import annotations

import re
from pathlib import Path

from app.domain import ParsedDeck, ParsedLine

# "4 Lightning Bolt" / "4x Lightning Bolt" / "1 Ragavan, Nimble Pilferer (MH2) 138"
LINE_RE = re.compile(
    r"^\s*(\d+)\s*[xX]?\s+(.+?)(?:\s+\(([A-Za-z0-9]+)\)\s*(\d+[a-zA-Z]?)?)?\s*$"
)
SECTION_RE = re.compile(
    r"^(deck|main|mainboard|main deck|sideboard|side|sb|commander|companion)\s*:?\s*$",
    re.IGNORECASE,
)
ARENA_SKIP = re.compile(r"^(about|name|deck|sideboard)\s*$", re.IGNORECASE)


def parse_decklist_text(text: str) -> ParsedDeck:
    parsed = ParsedDeck(source_format="text")
    board = "main"
    saw_deck_header = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue

        # Arena "About" / "Name ..." blocks
        if line.lower().startswith("name "):
            continue
        if ARENA_SKIP.match(line):
            lower = line.lower()
            if lower in ("sideboard", "side"):
                board = "side"
                saw_deck_header = True
            elif lower in ("deck", "mainboard", "main"):
                board = "main"
                saw_deck_header = True
            continue

        section = SECTION_RE.match(line)
        if section:
            key = section.group(1).lower()
            if key in ("sideboard", "side", "sb"):
                board = "side"
            elif key in ("deck", "main", "mainboard", "main deck"):
                board = "main"
            else:
                # commander/companion — treat as main for now
                board = "main"
            saw_deck_header = True
            continue

        # Blank line after main often starts sideboard in MTGO exports
        match = LINE_RE.match(line)
        if not match:
            # Try without qty as single copy? Skip unknown
            if re.match(r"^[A-Za-z]", line) and not saw_deck_header:
                parsed.errors.append(f"Unrecognized line: {line}")
            continue

        qty = int(match.group(1))
        name = match.group(2).strip()
        # Strip trailing set info if regex didn't catch nested forms
        name = re.sub(r"\s+\[[A-Za-z0-9]+\]\s*$", "", name).strip()
        set_code = match.group(3)
        collector = match.group(4)
        parsed.lines.append(
            ParsedLine(
                quantity=qty,
                name=name,
                set_code=set_code,
                collector_number=collector,
                board=board,
            )
        )

    return parsed


def parse_file_bytes(filename: str, data: bytes) -> ParsedDeck:
    """Dispatch by extension; text/arena primary, office/pdf best-effort."""
    from app.ingest.documents import extract_text_from_file

    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".text", ".dec", ".dek", ""}:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")
        parsed = parse_decklist_text(text)
        parsed.source_format = "txt"
        return parsed

    text, err = extract_text_from_file(filename, data)
    if err:
        return ParsedDeck(errors=[err], source_format=suffix.lstrip(".") or "unknown")
    parsed = parse_decklist_text(text)
    parsed.source_format = suffix.lstrip(".") or "file"
    return parsed

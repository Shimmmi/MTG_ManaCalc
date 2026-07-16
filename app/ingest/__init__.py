from __future__ import annotations

import re
from pathlib import Path

from app.domain import ParsedDeck, ParsedLine

# "4 Lightning Bolt" / "4x Lightning Bolt" / "1 Ragavan, Nimble Pilferer (MH2) 138"
LINE_RE = re.compile(
    r"^\s*(\d+)\s*[xX]?\s+(.+?)(?:\s+\(([A-Za-z0-9]+)\)\s*(\d+[a-zA-Z]?)?)?\s*$"
)
SECTION_RE = re.compile(
    r"^(deck|main|mainboard|main\s+deck|sideboard|side\s+board|side|sb|"
    r"commander|companion)\s*:?\s*$",
    re.IGNORECASE,
)
ARENA_SKIP = re.compile(
    r"^(about|name|deck|mainboard|sideboard|side)\s*$",
    re.IGNORECASE,
)


def _main_side_counts(parsed: ParsedDeck) -> tuple[int, int]:
    main = sum(l.quantity for l in parsed.lines if l.board == "main")
    side = sum(l.quantity for l in parsed.lines if l.board == "side")
    return main, side


def _annotate_board_sizes(parsed: ParsedDeck) -> None:
    main, side = _main_side_counts(parsed)
    if main == 60 and side == 15:
        parsed.notes.append("Main 60 + Sideboard 15 — разделение OK")
    elif main == 75 and side == 0:
        parsed.notes.append(
            "75 карт в main без sideboard — добавьте заголовок Sideboard "
            "или пустую строку между main и SB"
        )
    elif main == 60 and side != 15 and side > 0:
        parsed.notes.append(f"Main 60 + Sideboard {side} (ожидается 15 для Standard)")


def parse_decklist_text(text: str) -> ParsedDeck:
    parsed = ParsedDeck(source_format="text")
    board = "main"
    saw_deck_header = False
    switched_to_side = False
    main_cards_seen = 0

    for raw_line in text.splitlines():
        line = raw_line.strip()

        # Blank line: MTGO-style main → sideboard separator (once)
        if not line:
            if (
                board == "main"
                and main_cards_seen > 0
                and not switched_to_side
            ):
                board = "side"
                switched_to_side = True
            continue

        if line.startswith("#") or line.startswith("//"):
            continue

        # Arena "About" / "Name ..." blocks
        if line.lower().startswith("name "):
            continue
        if ARENA_SKIP.match(line):
            lower = line.lower()
            if lower in ("sideboard", "side"):
                board = "side"
                switched_to_side = True
                saw_deck_header = True
            elif lower in ("deck", "mainboard", "main"):
                board = "main"
                saw_deck_header = True
            continue

        section = SECTION_RE.match(line)
        if section:
            key = re.sub(r"\s+", " ", section.group(1).lower())
            if key in ("sideboard", "side board", "side", "sb"):
                board = "side"
                switched_to_side = True
            elif key in ("deck", "main", "mainboard", "main deck"):
                board = "main"
            else:
                # commander/companion — treat as main for now
                board = "main"
            saw_deck_header = True
            continue

        match = LINE_RE.match(line)
        if not match:
            if re.match(r"^[A-Za-z]", line) and not saw_deck_header:
                parsed.errors.append(f"Unrecognized line: {line}")
            continue

        qty = int(match.group(1))
        name = match.group(2).strip()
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
        if board == "main":
            main_cards_seen += qty

    _annotate_board_sizes(parsed)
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

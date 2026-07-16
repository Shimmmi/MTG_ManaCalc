"""Fetch Standard meta decklists from magic.gg (Spicerack replacement)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.logging_setup import get_logger
from app.meta.spicerack import format_http_error

log = get_logger(__name__)

RANKED_SLUG_RE = re.compile(
    r"^/decklists/traditional-standard-ranked-decklists-", re.I
)
# Paper / event Standard tops on magic.gg (exclude Historic/Modern/Cube/etc.)
PAPER_STANDARD_RE = re.compile(
    r"^/decklists/.+standard.+(decklist|top)", re.I
)
EXCLUDE_FORMAT_RE = re.compile(
    r"historic|modern|pioneer|legacy|vintage|pauper|cube|timeless|alchemy|brawl",
    re.I,
)
HREF_RE = re.compile(r'href="(/decklists/[^"#?]+)"', re.I)
DECK_LIST_RE = re.compile(
    r"<deck-list\b[^>]*>(.*?)</deck-list>", re.I | re.S
)
MAIN_DECK_RE = re.compile(r"<main-deck\b[^>]*>(.*?)</main-deck>", re.I | re.S)
SIDE_BOARD_RE = re.compile(r"<side-board\b[^>]*>(.*?)</side-board>", re.I | re.S)
CARD_LINE_RE = re.compile(r"^\s*(\d+)\s+(.+?)\s*$", re.M)


@dataclass(frozen=True)
class DecklistLink:
    path: str
    kind: str  # ranked | paper


def _headers() -> dict[str, str]:
    return {
        "User-Agent": "ManaCalcBot/0.1 (meta-sync; +https://github.com/)",
        "Accept": "text/html,application/xhtml+xml",
    }


def classify_decklist_path(path: str) -> str | None:
    """Return 'ranked', 'paper', or None if not Standard meta-relevant."""
    path = path.split("?")[0]
    if RANKED_SLUG_RE.search(path):
        return "ranked"
    if EXCLUDE_FORMAT_RE.search(path) and "standard" not in path.lower():
        return None
    if "historic" in path.lower() or "modern" in path.lower():
        return None
    if "cube" in path.lower() or "vintage" in path.lower():
        return None
    if PAPER_STANDARD_RE.search(path) and "traditional-standard-ranked" not in path:
        return "paper"
    if "standard" in path.lower() and ("top-" in path.lower() or "top_" in path.lower()):
        return "paper"
    return None


def parse_index_links(html: str) -> list[DecklistLink]:
    """Extract unique decklist paths from magic.gg/decklists index HTML."""
    seen: set[str] = set()
    out: list[DecklistLink] = []
    for path in HREF_RE.findall(html):
        if path in seen:
            continue
        kind = classify_decklist_path(path)
        if not kind:
            continue
        seen.add(path)
        out.append(DecklistLink(path=path, kind=kind))
    return out


def select_meta_pages(
    links: list[DecklistLink],
    *,
    ranked_weeks: int = 4,
    paper_pages: int = 3,
) -> list[DecklistLink]:
    ranked = [x for x in links if x.kind == "ranked"][: max(0, ranked_weeks)]
    paper = [x for x in links if x.kind == "paper"][: max(0, paper_pages)]
    # preserve index order; ranked first then paper not already included
    chosen: list[DecklistLink] = []
    paths: set[str] = set()
    for item in ranked + paper:
        if item.path in paths:
            continue
        paths.add(item.path)
        chosen.append(item)
    return chosen


def _block_to_lines(block: str) -> list[str]:
    lines: list[str] = []
    for m in CARD_LINE_RE.finditer(block):
        qty, name = m.group(1), m.group(2).strip()
        if name:
            lines.append(f"{qty} {name}")
    return lines


def extract_decklists_from_html(html: str) -> list[str]:
    """Parse <deck-list><main-deck>…</main-deck><side-board>… into Arena-ish text."""
    decks: list[str] = []
    for block in DECK_LIST_RE.findall(html):
        main_m = MAIN_DECK_RE.search(block)
        if not main_m:
            continue
        main_lines = _block_to_lines(main_m.group(1))
        if not main_lines:
            continue
        parts = ["Deck", *main_lines]
        side_m = SIDE_BOARD_RE.search(block)
        if side_m:
            side_lines = _block_to_lines(side_m.group(1))
            if side_lines:
                parts.extend(["", "Sideboard", *side_lines])
        decks.append("\n".join(parts))
    return decks


async def _get_html(client: httpx.AsyncClient, url: str) -> str:
    resp = await client.get(url)
    resp.raise_for_status()
    return resp.text


async def fetch_standard_meta_decklists(settings: Settings) -> list[str]:
    """Pull recent Standard decklists from magic.gg (via MAGICGG_BASE_URL)."""
    base = (settings.magicgg_base_url or "https://magic.gg").rstrip("/")
    host = urlparse(base).hostname or "magic.gg"
    ranked_weeks = getattr(settings, "meta_magicgg_ranked_weeks", 4) or 4
    paper_pages = getattr(settings, "meta_magicgg_paper_pages", 3) or 3

    timeout = httpx.Timeout(60.0, connect=15.0)
    texts: list[str] = []
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers=_headers()
        ) as client:
            index_html = await _get_html(client, f"{base}/decklists")
            links = parse_index_links(index_html)
            pages = select_meta_pages(
                links, ranked_weeks=ranked_weeks, paper_pages=paper_pages
            )
            if not pages:
                raise RuntimeError(
                    "magic.gg index: no Traditional Standard ranked / Standard paper links"
                )
            log.info(
                "magicgg_pages_selected",
                count=len(pages),
                paths=[p.path for p in pages],
            )
            for page in pages:
                url = f"{base}{page.path}" if page.path.startswith("/") else f"{base}/{page.path}"
                html = await _get_html(client, url)
                found = extract_decklists_from_html(html)
                log.info("magicgg_page_decks", path=page.path, decks=len(found))
                texts.extend(found)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, RuntimeError) and str(exc).strip():
            raise
        raise RuntimeError(format_http_error(exc, host_hint=host)) from exc

    if not texts:
        raise RuntimeError("magic.gg: parsed 0 decklists from selected pages")
    return texts

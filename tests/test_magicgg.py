from pathlib import Path

from app.ingest import parse_decklist_text
from app.meta.magicgg import (
    classify_decklist_path,
    extract_decklists_from_html,
    parse_index_links,
    select_meta_pages,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_classify_ranked_and_paper():
    assert classify_decklist_path(
        "/decklists/traditional-standard-ranked-decklists-july-13-2026"
    ) == "ranked"
    assert (
        classify_decklist_path(
            "/decklists/magic-spotlight-secrets-chiba-2026-top-8-standard-decklists"
        )
        == "paper"
    )
    assert (
        classify_decklist_path(
            "/decklists/arena-championship-12-historic-decklists-a-k"
        )
        is None
    )
    assert (
        classify_decklist_path(
            "/decklists/2026-magic-online-champions-showcase-season-1-modern-decklists"
        )
        is None
    )


def test_parse_index_selects_ranked():
    html = (FIXTURES / "magicgg_index.html").read_text(encoding="utf-8")
    links = parse_index_links(html)
    ranked = [x for x in links if x.kind == "ranked"]
    assert ranked
    assert "traditional-standard-ranked" in ranked[0].path
    chosen = select_meta_pages(links, ranked_weeks=2, paper_pages=1)
    assert len([c for c in chosen if c.kind == "ranked"]) == 2


def test_extract_decklists_from_fixture():
    html = (FIXTURES / "magicgg_ranked_page.html").read_text(encoding="utf-8")
    decks = extract_decklists_from_html(html)
    assert len(decks) >= 1
    parsed = parse_decklist_text(decks[0])
    names = {line.name for line in parsed.lines if line.board == "main"}
    assert "Plains" in names or "Island" in names
    assert sum(line.quantity for line in parsed.lines if line.board == "main") >= 50

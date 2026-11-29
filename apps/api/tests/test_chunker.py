from datetime import date
from pathlib import Path

import pytest

from app.rag.chunker import (
    MAX_TOKENS,
    chunk_directory,
    chunk_document,
    count_tokens,
    parse_markdown,
)
from app.rag.models import DocMeta

POLICIES = Path(__file__).resolve().parents[3] / "data" / "policies"


def _doc(**kw: object) -> DocMeta:
    base = dict(
        id="d",
        title="Doc",
        doc_type="policy",
        tiers=["all"],
        effective_date=date(2026, 1, 1),
        version="1",
    )
    base.update(kw)
    return DocMeta.model_validate(base)


@pytest.fixture(scope="module")
def all_chunks():  # type: ignore[no-untyped-def]
    return chunk_directory(POLICIES)


def test_every_chunk_within_budget(all_chunks) -> None:  # type: ignore[no-untyped-def]
    assert all_chunks
    for c in all_chunks:
        assert count_tokens(c.content) <= MAX_TOKENS, c.id


def test_ids_are_unique_and_stable(all_chunks) -> None:  # type: ignore[no-untyped-def]
    ids = [c.id for c in all_chunks]
    assert len(ids) == len(set(ids))
    again = chunk_directory(POLICIES)
    assert [c.content_hash for c in again] == [c.content_hash for c in all_chunks]


def test_breadcrumb_and_tier_header_in_embed_text(all_chunks) -> None:  # type: ignore[no-untyped-def]
    c = next(c for c in all_chunks if c.section_path.endswith("Monthly Plans"))
    assert c.section_path == "Refund Policy > Pro Tier Refunds > Monthly Plans"
    assert c.tiers == ["pro"]
    assert c.embed_text.startswith(
        "Refund Policy > Pro Tier Refunds > Monthly Plans\nApplies to: Pro tier"
    )
    # citation text stays clean (no breadcrumb)
    assert not c.content.startswith("Refund Policy >")


def test_tier_markers_inherit_and_override() -> None:
    body = (
        "# Doc\n\n## Pro stuff\n<!-- tiers: pro -->\n\nPro text.\n\n"
        "### Child\n\nChild text inherits pro.\n\n## Everyone\n\nShared text.\n"
    )
    sections = {s.heading: s for s in parse_markdown(body, _doc())}
    assert sections["Pro stuff"].tiers == ["pro"]
    assert sections["Child"].tiers == ["pro"]
    assert sections["Everyone"].tiers == ["all"]


def test_doc_level_tiers_apply(all_chunks) -> None:  # type: ignore[no-untyped-def]
    api = [c for c in all_chunks if c.doc_id == "troubleshooting-api"]
    assert api and all(c.tiers == ["pro", "enterprise"] for c in api)


def test_tables_and_lists_never_split(all_chunks) -> None:  # type: ignore[no-untyped-def]
    table_chunks = [c for c in all_chunks if "| Code | Meaning |" in c.content]
    assert len(table_chunks) == 1
    assert "SYNC-600" in table_chunks[0].content  # last row in same chunk as header

    steps = next(c for c in all_chunks if c.section_path.endswith("Files Not Syncing"))
    for n in range(1, 6):
        assert f"{n}. " in steps.content


def test_oversized_section_splits_with_overlap_inside_section() -> None:
    sentence = "Refunds for annual plans are calculated pro rata on unused full months only. "
    body = (
        "# Doc\n\n## Long\n\n"
        + (sentence * 80)
        + "\n\n## Next\n\nShort but meaningful next section text here."
    )
    chunks = chunk_document(_doc(), body)
    long_chunks = [c for c in chunks if c.section_path == "Doc > Long"]
    assert len(long_chunks) >= 2
    assert all(count_tokens(c.content) <= MAX_TOKENS + 80 for c in long_chunks)
    # overlap: the second chunk starts with text from the end of the first
    assert long_chunks[1].content.split(".")[0] in long_chunks[0].content
    # overlap never leaks into the next section
    nxt = next(c for c in chunks if c.section_path == "Doc > Next")
    assert "Refunds for annual" not in nxt.content


def test_tiny_sibling_sections_merge_only_within_same_scope() -> None:
    body = (
        "# Doc\n\n## A\n\nSection A has enough words to stand on its own as a chunk, "
        "describing billing cycles, payment methods, invoices and what they contain in detail.\n\n"
        "## B\n\nTiny.\n\n## C\n<!-- tiers: pro -->\n\nAlso tiny.\n"
    )
    chunks = chunk_document(_doc(), body)
    paths = [c.section_path for c in chunks]
    assert "Doc > A / B" in paths  # B merged into A (same parent, same tiers)
    assert "Doc > C" in paths  # C has different tiers -> never merged


def test_bad_tier_marker_raises() -> None:
    with pytest.raises(ValueError):
        parse_markdown("# Doc\n\n## X\n<!-- tiers: gold -->\n\ntext\n", _doc())

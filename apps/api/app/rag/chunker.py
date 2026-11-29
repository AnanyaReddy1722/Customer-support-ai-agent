"""Structure-aware Markdown chunker for support policies.

Why not fixed-size windows? Support policies are hierarchical and tier-specific:
"Refund Policy > Pro Tier > Monthly Plans" carries meaning that a 512-token window
cuts in half, and a refund limit table split across two chunks is worse than useless.

Strategy
1. Split on headings (H1-H3); every section knows its breadcrumb path.
2. Within a section, split into *atomic blocks*: paragraphs, whole lists, whole tables.
   Lists and tables are never split (troubleshooting steps must stay in order).
3. Greedily pack blocks into chunks of <= MAX_TOKENS. Oversized prose blocks are split
   at sentence boundaries; when a section spans several chunks, the tail of the previous
   chunk (<= OVERLAP_TOKENS) is carried over — overlap never crosses a section boundary.
4. Tiny sections (< MIN_TOKENS) merge into the previous chunk when they share the same
   parent heading and tier scope and the result stays <= MERGE_TARGET_TOKENS, so we
   don't index 30-token fragments but also don't dilute chunks with unrelated topics.
5. Each section can narrow tier applicability with `<!-- tiers: pro, enterprise -->`
   directly under its heading; children inherit. Tiers are stored as metadata and used
   as a hard SQL filter at retrieval time.
6. The *embedded* text is prefixed with a contextual header (breadcrumb + "Applies to"),
   while the *citation* text stays clean.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import frontmatter
import tiktoken

from app.rag.models import Chunk, DocMeta, TierTag

MAX_TOKENS = 450
MIN_TOKENS = 35
MERGE_TARGET_TOKENS = 250  # small sections only merge while the result stays focused
OVERLAP_TOKENS = 60

_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_TIERS_MARKER = re.compile(r"^<!--\s*tiers:\s*([a-z,\s]+?)\s*-->$", re.IGNORECASE)
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(*])")
_VALID_TIERS: set[str] = {"free", "pro", "enterprise", "all"}
_TIER_LABEL = {"free": "Free", "pro": "Pro", "enterprise": "Enterprise"}


@lru_cache(maxsize=1)
def _encoder() -> tiktoken.Encoding:
    # text-embedding-3-* uses cl100k_base
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoder().encode(text))


# ───────────────────────────── parsing ─────────────────────────────


@dataclass
class Block:
    kind: str  # "paragraph" | "list" | "table"
    text: str

    @property
    def tokens(self) -> int:
        return count_tokens(self.text)


@dataclass
class Section:
    path: list[str]  # heading titles from H1 down
    level: int
    tiers: list[TierTag]
    blocks: list[Block] = field(default_factory=list)

    @property
    def heading(self) -> str:
        return self.path[-1]


def _parse_tiers(raw: str) -> list[TierTag]:
    tiers = [t.strip().lower() for t in raw.split(",") if t.strip()]
    bad = [t for t in tiers if t not in _VALID_TIERS]
    if bad:
        raise ValueError(f"Unknown tier(s) in marker: {bad}")
    return tiers  # type: ignore[return-value]


def _split_blocks(lines: list[str]) -> list[Block]:
    """Group raw lines into atomic paragraph / list / table blocks."""
    blocks: list[Block] = []
    buf: list[str] = []
    kind = ""

    def flush() -> None:
        nonlocal buf, kind
        text = "\n".join(buf).strip()
        if text:
            blocks.append(Block(kind=kind or "paragraph", text=text))
        buf, kind = [], ""

    for line in lines:
        stripped = line.strip()
        if not stripped:
            # Blank lines end paragraphs, but a list may continue after a blank line.
            if kind != "list":
                flush()
            continue
        line_kind = (
            "table"
            if stripped.startswith("|")
            else "list"
            if _LIST_ITEM.match(line)
            else "continuation"
            if kind == "list" and line.startswith(("  ", "\t"))
            else "paragraph"
        )
        if line_kind == "continuation":
            buf.append(line)
            continue
        if kind and line_kind != kind:
            flush()
        kind = line_kind
        buf.append(line)
    flush()
    return blocks


def parse_markdown(body: str, doc: DocMeta) -> list[Section]:
    sections: list[Section] = []
    stack: list[Section] = []
    current = Section(path=[doc.title], level=1, tiers=list(doc.tiers))
    pending_lines: list[str] = []
    awaiting_marker = False

    def close_current() -> None:
        current.blocks = _split_blocks(pending_lines)
        sections.append(current)

    for line in body.splitlines():
        m = _HEADING.match(line)
        if m:
            close_current()
            pending_lines = []
            level, title = len(m.group(1)), m.group(2).strip()
            if level == 1:
                # H1 is the document title; content under it is the intro.
                stack = []
                current = Section(path=[doc.title], level=1, tiers=list(doc.tiers))
            else:
                while stack and stack[-1].level >= level:
                    stack.pop()
                parent_path = stack[-1].path if stack else [doc.title]
                parent_tiers = stack[-1].tiers if stack else list(doc.tiers)
                current = Section(path=[*parent_path, title], level=level, tiers=list(parent_tiers))
                stack.append(current)
            awaiting_marker = True
            continue
        if awaiting_marker and line.strip():
            awaiting_marker = False
            marker = _TIERS_MARKER.match(line.strip())
            if marker:
                current.tiers = _parse_tiers(marker.group(1))
                continue
        pending_lines.append(line)
    close_current()
    return [s for s in sections if s.blocks]


# ───────────────────────────── packing ─────────────────────────────


def _split_oversized(block: Block) -> list[Block]:
    """Split an oversized prose block at sentence boundaries. Lists/tables stay whole."""
    if block.kind != "paragraph" or block.tokens <= MAX_TOKENS:
        return [block]
    out: list[Block] = []
    buf: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(block.text):
        candidate = " ".join([*buf, sentence])
        if buf and count_tokens(candidate) > MAX_TOKENS:
            out.append(Block("paragraph", " ".join(buf)))
            buf = [sentence]
        else:
            buf.append(sentence)
    if buf:
        out.append(Block("paragraph", " ".join(buf)))
    return out


def _tail_overlap(blocks: list[Block]) -> list[Block]:
    """Last sentences of the previous chunk (<= OVERLAP_TOKENS) to seed the next one."""
    if not blocks or blocks[-1].kind != "paragraph":
        return []  # never duplicate a table or list
    sentences = _SENTENCE_SPLIT.split(blocks[-1].text)
    tail: list[str] = []
    for s in reversed(sentences):
        if count_tokens(" ".join([s, *tail])) > OVERLAP_TOKENS:
            break
        tail.insert(0, s)
    if not tail or (len(tail) == len(sentences) and len(blocks) == 1):
        return []
    return [Block("paragraph", " ".join(tail))]


@dataclass
class _Draft:
    path: list[str]
    tiers: list[TierTag]
    parts: list[str]  # rendered markdown pieces (may include merged sub-headings)

    @property
    def text(self) -> str:
        return "\n\n".join(self.parts).strip()

    @property
    def tokens(self) -> int:
        return count_tokens(self.text)


def _pack_section(section: Section) -> list[_Draft]:
    blocks = [b for blk in section.blocks for b in _split_oversized(blk)]
    drafts: list[_Draft] = []
    current: list[Block] = []

    def emit() -> None:
        if current:
            drafts.append(_Draft(section.path, section.tiers, [b.text for b in current]))

    for block in blocks:
        trial = "\n\n".join(b.text for b in [*current, block])
        if current and count_tokens(trial) > MAX_TOKENS:
            emit()
            current = [*_tail_overlap(current), block]
        else:
            current.append(block)
    emit()
    return drafts


def _same_scope(a: _Draft, b: _Draft) -> bool:
    return sorted(a.tiers) == sorted(b.tiers) and a.path[:-1] == b.path[:-1]


def _merge_small(drafts: list[_Draft]) -> list[_Draft]:
    merged: list[_Draft] = []
    for d in drafts:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and d.tokens < MIN_TOKENS
            and _same_scope(prev, d)
            and prev.tokens + d.tokens <= MERGE_TARGET_TOKENS
        ):
            # Keep the merged sibling's heading inline so its context is not lost.
            prev.parts.append(f"**{d.path[-1]}**\n\n{d.text}")
            if prev.path[-1] != d.path[-1]:
                prev.path = [*prev.path[:-1], f"{prev.path[-1]} / {d.path[-1]}"]
            continue
        merged.append(d)
    return merged


# ───────────────────────────── public API ─────────────────────────────


def _tier_header(tiers: list[TierTag]) -> str:
    if "all" in tiers:
        return "Applies to: all plans (Free, Pro, Enterprise)"
    return "Applies to: " + ", ".join(f"{_TIER_LABEL[t]} tier" for t in tiers)


def build_embed_text(doc: DocMeta, path: list[str], tiers: list[TierTag], content: str) -> str:
    breadcrumb = " > ".join(path)
    return f"{breadcrumb}\n{_tier_header(tiers)}\n\n{content}"


def chunk_document(doc: DocMeta, body: str, embedding_model: str = "") -> list[Chunk]:
    drafts: list[_Draft] = []
    for section in parse_markdown(body, doc):
        drafts.extend(_pack_section(section))
    drafts = _merge_small(drafts)

    chunks: list[Chunk] = []
    for i, d in enumerate(drafts):
        content = d.text
        embed_text = build_embed_text(doc, d.path, d.tiers, content)
        digest = hashlib.sha256(f"{embedding_model}\n{embed_text}".encode()).hexdigest()
        chunks.append(
            Chunk(
                id=f"{doc.id}::{i:03d}",
                doc_id=doc.id,
                doc_title=doc.title,
                doc_type=doc.doc_type,
                section_path=" > ".join(d.path),
                tiers=d.tiers,
                effective_date=doc.effective_date,
                version=doc.version,
                ordinal=i,
                content=content,
                embed_text=embed_text,
                token_count=count_tokens(embed_text),
                content_hash=digest,
            )
        )
    return chunks


def load_document(path: Path) -> tuple[DocMeta, str]:
    post = frontmatter.load(path)
    meta = DocMeta.model_validate(post.metadata)
    return meta, post.content


def chunk_directory(directory: Path, embedding_model: str = "") -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.md")):
        meta, body = load_document(path)
        chunks.extend(chunk_document(meta, body, embedding_model))
    return chunks

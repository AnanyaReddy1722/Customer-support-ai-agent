"""Typed models shared by chunking, ingestion and retrieval."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Tier = Literal["free", "pro", "enterprise"]
TierTag = Literal["free", "pro", "enterprise", "all"]
DocType = Literal["policy", "troubleshooting"]


def _all_tiers() -> list[TierTag]:
    return ["all"]


class DocMeta(BaseModel):
    id: str
    title: str
    doc_type: DocType
    tiers: list[TierTag] = Field(default_factory=_all_tiers)
    effective_date: date
    version: str


class Chunk(BaseModel):
    id: str  # "<doc_id>::<ordinal>"
    doc_id: str
    doc_title: str
    doc_type: DocType
    section_path: str  # "Refund Policy > Pro Tier Refunds > Monthly Plans"
    tiers: list[TierTag]
    effective_date: date
    version: str
    ordinal: int
    content: str  # human-readable text, shown as citation
    embed_text: str  # breadcrumb + tier header + content
    token_count: int
    content_hash: str


class RetrievedChunk(BaseModel):
    id: str
    doc_id: str
    doc_title: str
    doc_type: DocType
    section_path: str
    tiers: list[TierTag]
    content: str
    cosine_similarity: float  # 0..1 — used by the confidence guardrail
    vector_rank: int | None  # rank in the vector candidate list (1-based)
    keyword_rank: int | None  # rank in the full-text candidate list (1-based)
    rrf_score: float  # fused score — used for ordering only

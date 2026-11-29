"""Knowledge-base search tool with the retrieval confidence gate built in."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agent.events import Citation
from app.core.chaos import chaos
from app.rag.guardrails import retrieval_confidence, split_by_threshold
from app.tools.base import Tool, ToolContext, ToolResult


class SearchPoliciesArgs(BaseModel):
    query: str = Field(
        min_length=3,
        max_length=300,
        description="A focused search query, e.g. 'Pro monthly refund window and limit'.",
    )
    doc_type: Literal["any", "policy", "troubleshooting"] = Field(
        default="any", description="Restrict to policies or troubleshooting guides."
    )


class SearchPolicies(Tool[SearchPoliciesArgs]):
    name = "search_policies"
    label = "Searching knowledge base"
    description = (
        "Search Lumora's official policy and troubleshooting documentation. Results are "
        "automatically filtered to the verified customer's tier (unverified users only see "
        "policies that apply to every plan). Call this before stating ANY policy, limit, "
        "timeline or troubleshooting step. Cite results as [ref:<chunk_id>]."
    )
    args_model = SearchPoliciesArgs

    async def run(self, args: SearchPoliciesArgs, ctx: ToolContext) -> ToolResult:
        if delay := chaos().slow_retrieval_ms:
            await asyncio.sleep(delay / 1000)
        tier = ctx.customer.tier if ctx.customer else None
        doc_type = None if args.doc_type == "any" else args.doc_type
        hits = await ctx.retriever.search(args.query, tier=tier, doc_type=doc_type, k=5)
        relevant, _ = split_by_threshold(hits)
        confidence = retrieval_confidence(hits)

        for h in relevant:
            ctx.emit(
                Citation(
                    chunk_id=h.id,
                    doc_title=h.doc_title,
                    section_path=h.section_path,
                    similarity=round(h.cosine_similarity, 3),
                )
            )
        data: dict[str, Any] = {
            "tier_filter": tier or "unverified (shared policies only)",
            "retrieval_confidence": round(confidence, 3),
            "results": [
                {
                    "chunk_id": h.id,
                    "section": h.section_path,
                    "applies_to": h.tiers,
                    "similarity": round(h.cosine_similarity, 3),
                    "content": h.content,
                }
                for h in relevant
            ],
        }
        if not relevant:
            # Low-similarity chunks are withheld entirely so the model has nothing
            # off-topic to "ground" a hallucination on.
            data["note"] = (
                "No sufficiently relevant documentation found. Do not answer from general "
                "knowledge; ask a clarifying question or escalate."
            )
        top = hits[0].cosine_similarity if hits else 0.0
        return ToolResult(
            data=data,
            summary=f"{len(relevant)} relevant passages (top similarity {top:.2f})",
            state_update={
                "retrieved": [h.model_dump() for h in relevant],
                "retrieval_confidence": confidence,
            },
        )

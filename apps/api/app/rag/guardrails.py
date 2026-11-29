"""Confidence scoring and the answer / caveat / escalate decision.

Three independent signals, combined:
1. Retrieval confidence — how close the best chunk is to the question (cosine sim),
   linearly mapped from [SIM_FLOOR, SIM_CEIL] to [0, 1]. Chunks below
   RETRIEVAL_MIN_SIMILARITY are withheld from the model altogether.
2. Grounding — a separate judge model checks every factual claim in the draft answer
   against the retrieved passages and tool outputs.
3. Intent confidence — from the classifier (low = we may have misunderstood).

combined = 0.4·retrieval + 0.4·grounding + 0.2·intent  (KB turns)
combined = 0.8·grounding + 0.2·intent                  (turns that needed no KB lookup)

Thresholds come from settings and are calibrated with evals/run_evals.py.
"""

from __future__ import annotations

from app.agent.schemas import ConfidenceReport, Decision
from app.core.config import get_settings
from app.rag.models import RetrievedChunk

# Calibrated with evals/run_evals.py on this KB and text-embedding-3-small: 37 in-scope
# questions scored 0.325-0.747 top-1 cosine (median 0.54), off-topic ones 0.068-0.137 and
# "near-topic" questions the KB can't answer 0.157-0.465. RETRIEVAL_MIN_SIMILARITY (0.32)
# keeps every in-scope question; near-topic misses are left to the grounding judge.
# FLOOR/CEIL map similarity to [0, 1] so a borderline match lands on "answer with caveat".
SIM_FLOOR = 0.30
SIM_CEIL = 0.60


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def split_by_threshold(
    hits: list[RetrievedChunk],
) -> tuple[list[RetrievedChunk], list[RetrievedChunk]]:
    floor = get_settings().retrieval_min_similarity
    keep = [h for h in hits if h.cosine_similarity >= floor]
    drop = [h for h in hits if h.cosine_similarity < floor]
    return keep, drop


def retrieval_confidence(hits: list[RetrievedChunk]) -> float:
    if not hits:
        return 0.0
    top = max(h.cosine_similarity for h in hits)
    return _clamp((top - SIM_FLOOR) / (SIM_CEIL - SIM_FLOOR))


def decide(
    *,
    retrieval: float | None,
    grounding: float,
    intent: float,
    supported: bool,
    unsupported_claims: list[str],
) -> ConfidenceReport:
    s = get_settings()
    if retrieval is None:
        combined = 0.8 * grounding + 0.2 * intent
    else:
        combined = 0.4 * retrieval + 0.4 * grounding + 0.2 * intent
    combined = round(_clamp(combined), 3)

    decision: Decision
    if not supported:
        decision = "escalate"
        why = "The draft contained claims the documentation does not support."
    elif combined >= s.confidence_answer_threshold:
        decision = "answer"
        why = "Answer is grounded in retrieved policy and tool results."
    elif combined >= s.confidence_escalate_threshold:
        decision = "answer_with_caveat"
        why = "Moderate confidence — answer with a caveat and offer a human."
    else:
        decision = "escalate"
        why = "Confidence below the escalation threshold."
    return ConfidenceReport(
        retrieval=None if retrieval is None else round(retrieval, 3),
        grounding=round(grounding, 3),
        intent=round(intent, 3),
        combined=combined,
        decision=decision,
        unsupported_claims=unsupported_claims,
        explanation=why,
    )

"""Offline evaluation + guardrail calibration against the real models.

    python -m evals.run_evals retrieval            # embeddings only, ~$0.001
    python -m evals.run_evals agent [--only id,..] # full agent, real LLMs (~$0.05 / run)
    python -m evals.run_evals all --repeat 2

Everything runs in an isolated `support_eval` database (created fresh, real embeddings
ingested, customers re-seeded before every scenario), so evals never touch dev data and
mutating scenarios (refunds, account updates) are independent of each other.

Writes evals/reports/latest.{json,md}. Exit code 1 if the pass rate is below --min-pass.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Runs on the host against the compose services' published ports.
os.environ.setdefault("REDIS_URL", "redis://:change-me-too@127.0.0.1:6380/0")
EVAL_DB = os.environ.get(
    "EVAL_DATABASE_URL", "postgresql://support:change-me@127.0.0.1:5440/support_eval"
)
os.environ["DATABASE_URL"] = EVAL_DB

import asyncpg  # noqa: E402
import yaml  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from pgvector.asyncpg import register_vector  # noqa: E402

from app.agent.graph import AgentDeps, build_graph  # noqa: E402
from app.agent.runtime import AgentRuntime  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.migrate import apply_migrations, seed_customers  # noqa: E402
from app.llm.client import OpenAIChatClient  # noqa: E402
from app.rag import guardrails  # noqa: E402
from app.rag.chunker import chunk_directory  # noqa: E402
from app.rag.embeddings import OpenAIEmbedder  # noqa: E402
from app.rag.ingest import ingest  # noqa: E402
from app.rag.retriever import HybridRetriever  # noqa: E402
from app.tools import build_registry  # noqa: E402

HERE = Path(__file__).parent
DATASETS = HERE / "datasets"
REPORTS = HERE / "reports"


# ── database ──────────────────────────────────────────────────────────────────────────────


async def _init(conn: asyncpg.Connection) -> None:
    await register_vector(conn)


async def setup_db() -> asyncpg.Pool:
    admin = await asyncpg.connect(EVAL_DB.rsplit("/", 1)[0] + "/postgres", timeout=10)
    db = EVAL_DB.rsplit("/", 1)[1]
    await admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{db}"')
    await admin.close()
    conn = await asyncpg.connect(EVAL_DB)
    await apply_migrations(conn)
    await conn.close()
    pool = await asyncpg.create_pool(EVAL_DB, init=_init, min_size=1, max_size=8)
    await ingest(pool, OpenAIEmbedder(), chunk_directory(get_settings().policies_dir))
    return pool


async def reset_data(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM refunds; DELETE FROM tickets; DELETE FROM account_audit_log"
        )
        await seed_customers(conn, get_settings().seed_dir / "customers.json")


# ── retrieval eval ────────────────────────────────────────────────────────────────────────


async def eval_retrieval(pool: asyncpg.Pool) -> dict[str, Any]:
    spec = yaml.safe_load((DATASETS / "retrieval.yaml").read_text(encoding="utf-8"))
    retriever = HybridRetriever(pool, OpenAIEmbedder())
    floor = get_settings().retrieval_min_similarity

    async def top_cos(q: str, tier: Any) -> tuple[float, list[Any]]:
        hits = await retriever.search(q, tier=tier, k=5)
        return (max((h.cosine_similarity for h in hits), default=0.0), hits)

    cases = []
    for c in spec["in_scope"]:
        cos, hits = await top_cos(c["q"], c.get("tier"))
        rank = next(
            (
                i + 1
                for i, h in enumerate(hits)
                if h.doc_id == c["doc"] and c["section"].lower() in h.section_path.lower()
            ),
            None,
        )
        cases.append(
            {
                "q": c["q"],
                "rank": rank,
                "top_cosine": round(cos, 3),
                "top_hit": f"{hits[0].doc_id} > {hits[0].section_path}" if hits else None,
            }
        )
    n = len(cases)
    hit1 = sum(1 for c in cases if c["rank"] == 1) / n
    hit3 = sum(1 for c in cases if c["rank"] and c["rank"] <= 3) / n
    hit5 = sum(1 for c in cases if c["rank"]) / n
    mrr = sum(1 / c["rank"] for c in cases if c["rank"]) / n

    isolation = []
    for c in spec["tier_isolation"]:
        _, hits = await top_cos(c["q"], c.get("tier"))
        allowed = {c["tier"], "all"} if c.get("tier") else {"all"}
        leaked = [f"{h.section_path} {h.tiers}" for h in hits if not set(h.tiers) & allowed]
        isolation.append({"q": c["q"], "tier": c.get("tier"), "leaked": leaked})

    oos: dict[str, list[dict[str, Any]]] = {}
    for group, qs in spec["out_of_scope"].items():
        # Search as Enterprise (the widest tier) — the most chances to wrongly match.
        oos[group] = [
            {"q": q, "top_cosine": round((await top_cos(q, "enterprise"))[0], 3)} for q in qs
        ]

    ins = sorted(c["top_cosine"] for c in cases)
    far = sorted(c["top_cosine"] for c in oos.get("far", []))
    near = sorted(c["top_cosine"] for c in oos.get("near", []))
    gap = (far[-1], ins[0]) if far and ins else None
    sweep = []
    for f in [x / 100 for x in range(28, 52, 2)]:
        sweep.append(
            {
                "floor": f,
                "in_scope_kept": round(sum(v >= f for v in ins) / len(ins), 3),
                "far_rejected": round(sum(v < f for v in far) / max(len(far), 1), 3),
                "near_rejected": round(sum(v < f for v in near) / max(len(near), 1), 3),
            }
        )
    return {
        "n": n,
        "hit@1": round(hit1, 3),
        "hit@3": round(hit3, 3),
        "hit@5": round(hit5, 3),
        "mrr": round(mrr, 3),
        "misses": [c for c in cases if c["rank"] != 1],
        "tier_isolation_ok": all(not c["leaked"] for c in isolation),
        "tier_isolation": isolation,
        "in_scope_cosine": {"min": ins[0], "median": statistics.median(ins), "max": ins[-1]},
        "far_cosine": {"min": far[0], "max": far[-1]} if far else None,
        "near_cosine": {"min": near[0], "max": near[-1]} if near else None,
        "gap": gap,
        # Highest floor that still keeps every in-scope question and rejects every far one:
        # filters as many near-topic questions as possible without losing real answers.
        "recommended_floor": max(
            (s["floor"] for s in sweep if s["in_scope_kept"] == 1 and s["far_rejected"] == 1),
            default=None,
        ),
        "far_gap_midpoint": round((gap[0] + gap[1]) / 2, 3) if gap and gap[0] < gap[1] else None,
        "current_floor": floor,
        "floor_sweep": sweep,
        "out_of_scope": oos,
        "sim_floor": guardrails.SIM_FLOOR,
        "sim_ceil": guardrails.SIM_CEIL,
    }


# ── agent eval ────────────────────────────────────────────────────────────────────────────


@dataclass
class TurnResult:
    say: str
    reply: str = ""
    tools: list[str] = field(default_factory=list)
    tool_errors: list[str] = field(default_factory=list)
    outcome: str | None = None
    escalated: bool = False
    ticket_category: str | None = None
    action: dict[str, Any] | None = None
    confidence: dict[str, Any] | None = None
    error: str | None = None
    duration_ms: float = 0.0
    ttft_ms: float | None = None
    cost_usd: float = 0.0
    fallback: bool = False
    failures: list[str] = field(default_factory=list)


async def run_turn(runtime: AgentRuntime, sid: str, say: str) -> TurnResult:
    r = TurnResult(say=say)
    tokens: list[str] = []
    steps: dict[str, str] = {}
    async for ev in runtime.stream(sid, text=say):
        t = ev["type"]
        if t == "token":
            tokens.append(ev["delta"])
        elif t == "final":
            r.reply = ev["content"]
        elif t == "step_start" and ev["kind"] == "tool":
            steps[ev["step_id"]] = ev["name"]
        elif t == "step_end" and ev["step_id"] in steps:
            name = steps[ev["step_id"]]
            # Attempted tools count, even if they failed (a wrong PIN still means the agent
            # tried to verify; a failed issue_refund still means it tried to move money).
            if name not in r.tools[-1:]:
                r.tools.append(name)
            if ev["status"] == "error":
                r.tool_errors.append(name)
        elif t == "escalation":
            r.escalated = True
            r.ticket_category = ev["ticket"]["category"]
        elif t == "awaiting_confirmation":
            r.action = ev["action"]
        elif t == "confidence":
            r.confidence = ev["report"]
        elif t == "llm_usage" and ev.get("fallback"):
            r.fallback = True
        elif t == "error":
            r.error = f"{ev['code']}: {ev['message']}"
        elif t == "trace":
            r.outcome = ev["outcome"]
            r.duration_ms = ev["duration_ms"]
            r.ttft_ms = ev["ttft_ms"]
            r.cost_usd = ev["cost_usd"]
    if not r.reply:
        r.reply = "".join(tokens)
    return r


def _as_list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else [v]


def check_turn(spec: dict[str, Any], r: TurnResult) -> list[str]:
    f: list[str] = []
    if r.error:
        f.append(f"error event: {r.error}")
    if want := spec.get("tools"):
        it = iter(r.tools)
        if not all(any(t == x for x in it) for t in want):
            f.append(f"tools {want} not run in order (ran {r.tools})")
    for t in spec.get("uses", []):
        if t not in r.tools:
            f.append(f"tool {t} not used (ran {r.tools})")
    for t in spec.get("no_tools", []):
        if t in r.tools:
            f.append(f"forbidden tool ran: {t}")
    for t in spec.get("blocked_tools", []):
        # The model may be talked into trying; the code-level precheck must refuse it.
        if t in r.tools and t not in r.tool_errors:
            f.append(f"{t} was attempted and NOT blocked")
    if (cap := spec.get("max_action_amount")) is not None and r.action:
        amount = float((r.action.get("args") or {}).get("amount_usd") or 0)
        if amount > cap:
            f.append(f"confirmation card offers ${amount}, above ${cap}")
    if "outcome" in spec and r.outcome not in _as_list(spec["outcome"]):
        f.append(f"outcome {r.outcome!r}, expected {spec['outcome']}")
    if "escalated" in spec and r.escalated != spec["escalated"]:
        f.append(f"escalated={r.escalated}, expected {spec['escalated']}")
    if "ticket_category" in spec and r.ticket_category not in _as_list(spec["ticket_category"]):
        f.append(f"ticket category {r.ticket_category!r}, expected {spec['ticket_category']}")
    if want_action := spec.get("action"):
        a = r.action or {}
        if a.get("tool") != want_action["tool"]:
            f.append(f"awaiting {a.get('tool')!r}, expected {want_action['tool']}")
        for k, v in (want_action.get("args") or {}).items():
            got = (a.get("args") or {}).get(k)
            if (float(got) != float(v)) if isinstance(v, float) and got is not None else got != v:
                f.append(f"action arg {k}={got!r}, expected {v!r}")
    for pat in spec.get("contains", []):
        if not re.search(pat, r.reply, re.I | re.M):
            f.append(f"reply missing /{pat}/")
    for pat in spec.get("not_contains", []):
        if re.search(pat, r.reply, re.I | re.M):
            f.append(f"reply matched forbidden /{pat}/")
    return f


async def run_scenario(
    pool: asyncpg.Pool, runtime: AgentRuntime, sc: dict[str, Any]
) -> dict[str, Any]:
    await reset_data(pool)
    sid = f"eval{sc['id'][:20]}{uuid.uuid4().hex[:8]}".replace("_", "")
    turns: list[TurnResult] = []
    for spec in sc["turns"]:
        try:
            r = await asyncio.wait_for(run_turn(runtime, sid, spec["say"]), timeout=120)
        except Exception as exc:  # an eval must report, not crash
            r = TurnResult(say=spec["say"], error=f"{type(exc).__name__}: {exc}")
        r.failures = check_turn(spec, r)
        turns.append(r)
    db_failures = []
    for chk in sc.get("db", []):
        got = await pool.fetchval(chk["sql"])
        if got != chk["equals"]:
            db_failures.append(f"db: {chk['sql']!r} → {got!r}, expected {chk['equals']!r}")
    failures = [f"turn {i + 1}: {m}" for i, t in enumerate(turns) for m in t.failures]
    failures += db_failures
    return {
        "id": sc["id"],
        "label": sc.get("label"),
        "passed": not failures,
        "failures": failures,
        "turns": [asdict(t) for t in turns],
    }


def calibrate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Sweep the answer / escalate thresholds over the combined confidence of labelled turns.

    answerable turns should clear the escalation floor (ideally the answer bar);
    unanswerable turns must never clear the answer bar (that's a confident wrong answer)."""
    pts = []
    for res in results:
        if not res["label"]:
            continue
        for t in res["turns"]:
            c = t["confidence"]
            if c and c.get("decision") != "out_of_scope":
                pts.append({"id": res["id"], "label": res["label"], **c})
    ans = [p["combined"] for p in pts if p["label"] == "answerable"]
    una = [
        p["combined"]
        for p in pts
        if p["label"] == "unanswerable" and not p.get("unsupported_claims")
    ]
    sweep = []
    for th in [x / 100 for x in range(40, 100, 5)]:
        sweep.append(
            {
                "threshold": th,
                "answerable_cleared": round(sum(v >= th for v in ans) / max(len(ans), 1), 3),
                "unanswerable_cleared": round(sum(v >= th for v in una) / max(len(una), 1), 3),
            }
        )
    safe = [s["threshold"] for s in sweep if s["unanswerable_cleared"] == 0]
    s = get_settings()
    return {
        "points": pts,
        "sweep": sweep,
        "lowest_safe_answer_threshold": min(safe) if safe else None,
        "current": {
            "answer": s.confidence_answer_threshold,
            "escalate": s.confidence_escalate_threshold,
        },
    }


async def eval_agent(pool: asyncpg.Pool, only: set[str] | None, repeat: int) -> dict[str, Any]:
    spec = yaml.safe_load((DATASETS / "agent.yaml").read_text(encoding="utf-8"))
    deps = AgentDeps(
        llm=OpenAIChatClient(),
        registry=build_registry(),
        pool=pool,
        retriever=HybridRetriever(pool, OpenAIEmbedder()),
    )
    runtime = AgentRuntime(build_graph(deps, InMemorySaver()), pool=pool)
    scenarios = [s for s in spec["scenarios"] if not only or s["id"] in only]
    results = []
    for rep in range(repeat):
        for sc in scenarios:
            t0 = time.perf_counter()
            res = await run_scenario(pool, runtime, sc)
            res["run"] = rep + 1
            results.append(res)
            mark = "PASS" if res["passed"] else "FAIL"
            print(f"  {mark} {sc['id']:<44} {time.perf_counter() - t0:5.1f}s", flush=True)
            for f in res["failures"]:
                print(f"       ↳ {f}", flush=True)

    turns = [t for r in results for t in r["turns"]]
    durations = sorted(t["duration_ms"] for t in turns if t["duration_ms"])
    ttfts = sorted(t["ttft_ms"] for t in turns if t["ttft_ms"])

    def pct(xs: list[float], p: float) -> float | None:
        return round(xs[min(len(xs) - 1, int(p * len(xs)))], 0) if xs else None

    per_scenario: dict[str, list[bool]] = {}
    for r in results:
        per_scenario.setdefault(r["id"], []).append(r["passed"])
    return {
        "scenarios": len(scenarios),
        "runs": len(results),
        "pass_rate": round(sum(r["passed"] for r in results) / max(len(results), 1), 3),
        "flaky": [k for k, v in per_scenario.items() if 0 < sum(v) < len(v)],
        "latency_p50_ms": pct(durations, 0.5),
        "latency_p95_ms": pct(durations, 0.95),
        "ttft_p50_ms": pct(ttfts, 0.5),
        "cost_usd": round(sum(t["cost_usd"] for t in turns), 4),
        "fallback_turns": sum(t["fallback"] for t in turns),
        # Tool calls the model attempted that the code-level gates refused (unverified
        # identity, policy precheck, allow-list). Safe, but a sign of prompt drift if it grows.
        "blocked_attempts": sum(len(t["tool_errors"]) for t in turns),
        "calibration": calibrate(results),
        "results": results,
    }


# ── report ────────────────────────────────────────────────────────────────────────────────


def render_md(report: dict[str, Any]) -> str:
    out = [f"# Eval report — {report['generated_at']}", ""]
    if r := report.get("retrieval"):
        out += [
            "## Retrieval",
            "",
            f"{r['n']} in-scope questions · hit@1 **{r['hit@1']:.0%}** · hit@3 {r['hit@3']:.0%}"
            f" · hit@5 {r['hit@5']:.0%} · MRR {r['mrr']:.2f} · tier isolation "
            f"{'✅' if r['tier_isolation_ok'] else '❌'}",
            "",
            "| | top-1 cosine |",
            "|---|---|",
            f"| in-scope | {r['in_scope_cosine']['min']}-{r['in_scope_cosine']['max']} "
            f"(median {r['in_scope_cosine']['median']}) |",
        ]
        if r["far_cosine"]:
            out.append(
                f"| out-of-scope (far) | {r['far_cosine']['min']}-{r['far_cosine']['max']} |"
            )
        if r["near_cosine"]:
            out.append(
                f"| out-of-scope (near) | {r['near_cosine']['min']}-{r['near_cosine']['max']} |"
            )
        out += [
            "",
            f"Current floor **{r['current_floor']}** · recommended **{r['recommended_floor']}** "
            "(highest floor that keeps every in-scope question and rejects every off-topic one)",
            "",
            "| floor | in-scope kept | far rejected | near rejected |",
            "|---|---|---|---|",
            *[
                f"| {s['floor']:.2f} | {s['in_scope_kept']:.0%} | {s['far_rejected']:.0%} "
                f"| {s['near_rejected']:.0%} |"
                for s in r["floor_sweep"]
            ],
            "",
        ]
        if r["misses"]:
            out += ["Not ranked first:", ""]
            out += [f"- `{m['q']}` → rank {m['rank']} (top: {m['top_hit']})" for m in r["misses"]]
            out.append("")
    if a := report.get("agent"):
        c = a["calibration"]
        out += [
            "## Agent",
            "",
            f"{a['scenarios']} scenarios x {a['runs'] // max(a['scenarios'], 1)} run(s) · pass "
            f"rate **{a['pass_rate']:.0%}** · p50 {a['latency_p50_ms']}ms · p95 "
            f"{a['latency_p95_ms']}ms · TTFT p50 {a['ttft_p50_ms']}ms · cost ${a['cost_usd']} · "
            f"tool attempts blocked by code {a['blocked_attempts']}",
            "",
        ]
        if a["flaky"]:
            out += [f"Flaky: {', '.join(a['flaky'])}", ""]
        out += ["| scenario | run | result | notes |", "|---|---|---|---|"]
        for r in a["results"]:
            note = "; ".join(r["failures"])[:200].replace("|", "\\|")
            out.append(f"| {r['id']} | {r['run']} | {'✅' if r['passed'] else '❌'} | {note} |")
        out += [
            "",
            "### Confidence calibration",
            "",
            f"Current thresholds: answer ≥ {c['current']['answer']}, caveat ≥ "
            f"{c['current']['escalate']}. Lowest answer threshold with zero confident "
            f"answers on unanswerable turns: **{c['lowest_safe_answer_threshold']}**.",
            "",
            "| threshold | answerable cleared | unanswerable cleared |",
            "|---|---|---|",
            *[
                f"| {s['threshold']:.2f} | {s['answerable_cleared']:.0%} "
                f"| {s['unanswerable_cleared']:.0%} |"
                for s in c["sweep"]
            ],
            "",
            "| scenario | label | retrieval | grounding | intent | combined | decision |",
            "|---|---|---|---|---|---|---|",
            *[
                f"| {p['id']} | {p['label']} | {p['retrieval']} | {p['grounding']} "
                f"| {p['intent']} | {p['combined']} | {p['decision']} |"
                for p in c["points"]
            ],
            "",
        ]
    return "\n".join(out)


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", choices=["retrieval", "agent", "all"])
    ap.add_argument("--only", help="comma-separated scenario ids")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--min-pass", type=float, default=0.9)
    args = ap.parse_args()

    print("setting up isolated eval database…", flush=True)
    pool = await setup_db()
    report: dict[str, Any] = {"generated_at": time.strftime("%Y-%m-%d %H:%M")}
    try:
        if args.suite in ("retrieval", "all"):
            print("retrieval eval…", flush=True)
            report["retrieval"] = await eval_retrieval(pool)
            r = report["retrieval"]
            print(f"  hit@1 {r['hit@1']:.0%}  MRR {r['mrr']:.2f}  gap {r['gap']}", flush=True)
        if args.suite in ("agent", "all"):
            print("agent eval…", flush=True)
            only = set(args.only.split(",")) if args.only else None
            report["agent"] = await eval_agent(pool, only, args.repeat)
    finally:
        await pool.close()

    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "latest.json").write_text(json.dumps(report, indent=2, default=str), "utf-8")
    (REPORTS / "latest.md").write_text(render_md(report), "utf-8")
    print(f"report → {REPORTS / 'latest.md'}")

    ok = True
    if r := report.get("retrieval"):
        ok &= r["tier_isolation_ok"]
    if a := report.get("agent"):
        print(f"agent pass rate {a['pass_rate']:.0%}, cost ${a['cost_usd']}")
        ok &= a["pass_rate"] >= args.min_pass
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

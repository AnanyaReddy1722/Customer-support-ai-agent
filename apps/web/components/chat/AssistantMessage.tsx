"use client";

import { Bot, FileText, Mic, Scissors } from "lucide-react";

import { useChat, type AssistantTurn } from "@/store/chat";

import { ConfidenceBadge, ConfirmCard, ErrorCard, EscalationCard } from "./Cards";
import { Markdown } from "./Markdown";
import { StepTimeline } from "./StepTimeline";

function usageLine(turn: AssistantTurn) {
  const u = turn.usage;
  if (!u.llmCalls) return null;
  const secs =
    turn.totalMs != null
      ? (turn.totalMs / 1000).toFixed(1)
      : turn.endedAt
        ? ((turn.endedAt - turn.startedAt) / 1000).toFixed(1)
        : null;
  return [
    `${u.llmCalls} LLM call${u.llmCalls === 1 ? "" : "s"}`,
    `${(u.inputTokens + u.outputTokens).toLocaleString()} tokens`,
    `~$${u.costUsd.toFixed(4)}`,
    u.firstTokenMs != null ? `first token ${Math.round(u.firstTokenMs)}ms` : null,
    secs ? `${secs}s total` : null,
    u.fallbackUsed ? "fallback model" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function AssistantMessage({ turn, isLast }: { turn: AssistantTurn; isLast: boolean }) {
  const busy = useChat((s) => s.busy);
  const confirm = useChat((s) => s.confirm);
  const retry = useChat((s) => s.retry);

  const live = ["thinking", "streaming", "verifying"].includes(turn.phase);
  const usedCitations = Object.values(turn.citations).filter((c) => turn.content.includes(`[ref:${c.chunkId}]`));

  return (
    <div className="flex gap-3">
      <div className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-white">
        <Bot className="h-4 w-4" />
      </div>
      <div className="min-w-0 flex-1">
        {turn.modality === "voice" && (
          <div className="mb-1 flex items-center gap-1.5 text-[11px] text-slate-500">
            <Mic className="h-3 w-3" /> voice
            {turn.interrupted && (
              <span className="inline-flex items-center gap-1 rounded bg-rose-50 px-1.5 text-rose-600 dark:bg-rose-500/10">
                <Scissors className="h-3 w-3" /> interrupted
              </span>
            )}
          </div>
        )}
        {!turn.restored && <StepTimeline steps={turn.steps} live={live} />}

        {turn.content ? (
          <div
            className={`text-[15px] leading-relaxed transition-opacity ${
              turn.draftWithheld ? "line-through opacity-40" : turn.phase === "streaming" || turn.phase === "verifying" ? "opacity-80" : ""
            }`}
          >
            <Markdown text={turn.content} citations={turn.citations} />
            {turn.phase === "streaming" && <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-indigo-500 align-middle" />}
          </div>
        ) : (
          live && <div className="text-sm text-slate-400">Working on it…</div>
        )}

        {turn.phase === "verifying" && (
          <div className="mt-1 text-xs text-slate-500">Checking every claim against policy before finalising…</div>
        )}
        {turn.draftWithheld && (
          <div className="mt-1 text-xs text-rose-600">Draft withheld — it contained claims our documentation doesn&apos;t support.</div>
        )}

        {(turn.confidence || usedCitations.length > 0) && turn.phase === "final" && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {turn.confidence && <ConfidenceBadge report={turn.confidence} />}
            {usedCitations.map((c, i) => (
              <span
                key={c.chunkId}
                title={`${c.chunkId} · similarity ${c.similarity.toFixed(2)}`}
                className="inline-flex max-w-[260px] items-center gap-1 truncate rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300"
              >
                <FileText className="h-3 w-3 shrink-0" />
                <span className="font-semibold">{i + 1}</span>
                <span className="truncate">{c.sectionPath.split(" > ").slice(-2).join(" › ")}</span>
              </span>
            ))}
          </div>
        )}

        {turn.action && (
          <ConfirmCard
            action={turn.action}
            state={turn.action.state}
            disabled={busy || !isLast}
            onDecide={(ok) => void confirm(ok)}
          />
        )}
        {turn.escalation && <EscalationCard ticket={turn.escalation.ticket} reason={turn.escalation.reason} />}
        {turn.error && (
          <ErrorCard
            message={turn.error.message}
            retryable={turn.error.retryable && isLast}
            retryAt={turn.error.retryAt}
            disabled={busy}
            onRetry={() => void retry()}
          />
        )}

        {!live && usageLine(turn) && <div className="mt-2 text-[11px] tabular-nums text-slate-400">{usageLine(turn)}</div>}
      </div>
    </div>
  );
}

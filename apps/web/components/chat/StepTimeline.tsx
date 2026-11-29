"use client";

import { Check, ChevronDown, ChevronRight, Loader2, RotateCw, SkipForward, X } from "lucide-react";
import { useState } from "react";

import type { Step } from "@/store/chat";

const ICON = {
  running: <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500" />,
  ok: <Check className="h-3.5 w-3.5 text-emerald-600" />,
  error: <X className="h-3.5 w-3.5 text-rose-600" />,
  retrying: <RotateCw className="h-3.5 w-3.5 animate-spin text-amber-600" />,
  skipped: <SkipForward className="h-3.5 w-3.5 text-slate-400" />,
} as const;

function fmtMs(ms?: number) {
  if (ms == null) return "";
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
}

/** Live status of the agent's reasoning loop: tool calls prominent, graph nodes subtle. */
export function StepTimeline({ steps, live }: { steps: Step[]; live: boolean }) {
  const [open, setOpen] = useState(false);
  const visible = steps.filter((s) => s.kind === "tool" || s.status === "running" || s.name !== "agent");
  if (visible.length === 0) return null;

  const tools = steps.filter((s) => s.kind === "tool");
  const total = steps.reduce((acc, s) => acc + (s.durationMs ?? 0), 0);
  const expanded = live || open;

  return (
    <div className="mb-2 text-xs">
      {!live && (
        <button
          onClick={() => setOpen(!open)}
          className="flex items-center gap-1 text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
        >
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          {tools.length} tool call{tools.length === 1 ? "" : "s"} · {steps.length} steps · {fmtMs(total)}
        </button>
      )}
      {expanded && (
        <ol className="mt-1 space-y-1 border-l border-slate-200 pl-3 dark:border-slate-700">
          {visible.map((s) => (
            <li key={s.id} className="flex items-start gap-2" data-status={s.status}>
              <span className="mt-0.5">{ICON[s.status]}</span>
              <span className={s.kind === "tool" ? "font-medium text-slate-700 dark:text-slate-200" : "text-slate-500"}>
                {s.label}
                {s.status === "running" && "…"}
                {s.summary && s.status !== "running" && (
                  <span className={`ml-1.5 font-normal ${s.status === "error" ? "text-rose-600" : "text-slate-500"}`}>
                    — {s.summary}
                  </span>
                )}
                {(s.attempt ?? 1) > 1 && s.status === "ok" && (
                  <span className="ml-1.5 rounded bg-amber-100 px-1 text-[10px] text-amber-800">
                    recovered on attempt {s.attempt}
                  </span>
                )}
              </span>
              {s.durationMs != null && <span className="ml-auto shrink-0 tabular-nums text-slate-400">{fmtMs(s.durationMs)}</span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

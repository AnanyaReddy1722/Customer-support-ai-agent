"use client";

import { ArrowLeft, Mic, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { getSessionMetrics, getTrace, getTraces, type Metrics, type TraceDetail, type TraceSummary } from "@/lib/api";
import { useChat } from "@/store/chat";

import { TraceWaterfall } from "./TraceWaterfall";

const OUTCOME_TONE: Record<string, string> = {
  answer: "bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300",
  answer_with_caveat: "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
  escalate: "bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
  error: "bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
  awaiting_confirmation: "bg-indigo-100 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
  interrupted: "bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
};

const ms = (v: number | null | undefined) => (v == null ? "—" : v < 1000 ? `${Math.round(v)}ms` : `${(v / 1000).toFixed(1)}s`);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg bg-slate-50 px-2.5 py-2 dark:bg-slate-900" title={hint}>
      <div className="text-[10px] uppercase tracking-wide text-slate-500">{label}</div>
      <div className="text-sm font-semibold tabular-nums">{value}</div>
    </div>
  );
}

function MetricsGrid({ m }: { m: Metrics }) {
  return (
    <div className="space-y-2">
      <div className="grid grid-cols-3 gap-1.5">
        <Stat label="Turns" value={String(m.turns)} hint={`${m.voice_responses} voice responses`} />
        <Stat label="p50 latency" value={ms(m.latency_p50_ms)} hint="End-to-end chat turn" />
        <Stat label="p95 latency" value={ms(m.latency_p95_ms)} />
        <Stat label="TTFT p50" value={ms(m.ttft_p50_ms)} hint="Time to first answer token" />
        <Stat label="Voice p50" value={ms(m.voice_latency_p50_ms)} hint="End of your speech → first audio" />
        <Stat label="Cost" value={`$${m.cost_usd.toFixed(4)}`} hint="Estimated from the model price table" />
        <Stat label="Tokens" value={`${((m.input_tokens + m.output_tokens) / 1000).toFixed(1)}k`} hint={`${m.input_tokens} in / ${m.output_tokens} out`} />
        <Stat label="Tools" value={`${m.tool_calls}${m.tool_errors ? ` (${m.tool_errors}✗)` : ""}`} />
        <Stat label="Fallbacks" value={String(m.fallback_turns)} hint="Turns where the fallback model answered" />
      </div>
      {Object.keys(m.outcomes).length > 0 && (
        <div className="flex flex-wrap gap-1">
          {Object.entries(m.outcomes).map(([k, n]) => (
            <span key={k} className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${OUTCOME_TONE[k] ?? "bg-slate-100 text-slate-600"}`}>
              {k.replaceAll("_", " ")} · {n}
            </span>
          ))}
        </div>
      )}
      {m.by_model.length > 0 && (
        <table className="w-full text-[10.5px] tabular-nums">
          <thead className="text-slate-500">
            <tr>
              <th className="text-left font-normal">model</th>
              <th className="text-right font-normal">calls</th>
              <th className="text-right font-normal">tokens</th>
              <th className="text-right font-normal">cost</th>
            </tr>
          </thead>
          <tbody>
            {m.by_model.map((r) => (
              <tr key={r.model}>
                <td className="truncate pr-1">{r.model}</td>
                <td className="text-right">{r.calls}</td>
                <td className="text-right">{(r.input_tokens + r.output_tokens).toLocaleString()}</td>
                <td className="text-right">${r.cost_usd.toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function ObservabilityPanel() {
  const sessionId = useChat((s) => s.sessionId);
  const version = useChat((s) => s.traceVersion);
  const [metrics, setMetrics] = useState<Metrics>();
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [selected, setSelected] = useState<TraceDetail>();
  const [error, setError] = useState<string>();

  const load = useCallback(async () => {
    if (!sessionId) return;
    try {
      const [m, t] = await Promise.all([getSessionMetrics(sessionId), getTraces(sessionId)]);
      setMetrics(m);
      setTraces(t);
      setError(undefined);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load traces");
    }
  }, [sessionId]);

  useEffect(() => {
    // Refetch whenever a turn finishes (traceVersion bump) or the session changes.
    const t = setTimeout(() => void load(), 150);
    return () => clearTimeout(t);
  }, [load, version]);

  const open = async (id: string) => {
    try {
      setSelected(await getTrace(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load trace");
    }
  };

  if (selected) {
    return (
      <div className="space-y-2">
        <button onClick={() => setSelected(undefined)} className="flex items-center gap-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400">
          <ArrowLeft className="h-3 w-3" /> All traces
        </button>
        <div className="text-xs">
          <div className="font-medium">{selected.user_message ?? selected.kind}</div>
          <div className="text-slate-500">
            {ms(selected.duration_ms)} · {selected.llm_calls} LLM · {selected.tool_calls} tools · {selected.input_tokens + selected.output_tokens} tokens · $
            {selected.cost_usd.toFixed(5)} {selected.fallback_used && "· fallback used"}
          </div>
          <div className="font-mono text-[10px] text-slate-400">{selected.id}</div>
        </div>
        <TraceWaterfall trace={selected} />
        <p className="text-[10px] text-slate-400">Emails and PINs are masked before traces are stored.</p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">This session</h2>
        <button onClick={() => void load()} className="text-slate-400 hover:text-slate-600" aria-label="Refresh">
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
      </div>
      {error && <div className="text-xs text-rose-600">{error}</div>}
      {metrics && <MetricsGrid m={metrics} />}

      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Traces</h2>
      {traces.length === 0 && <div className="text-xs text-slate-400">Send a message to see its trace.</div>}
      <ul className="space-y-1">
        {traces.map((t) => (
          <li key={t.id}>
            <button
              onClick={() => void open(t.id)}
              className="w-full rounded-lg p-2 text-left text-xs ring-1 ring-slate-200 hover:bg-slate-50 dark:ring-slate-800 dark:hover:bg-slate-900"
            >
              <div className="flex items-center gap-1.5">
                {t.kind !== "chat_turn" && <Mic className="h-3 w-3 shrink-0 text-indigo-500" />}
                <span className="truncate font-medium">{t.user_message ?? t.kind}</span>
              </div>
              <div className="mt-1 flex items-center justify-between gap-2 text-[10.5px] text-slate-500">
                <span className="tabular-nums">
                  {ms(t.kind === "voice_response" ? t.ttft_ms : t.duration_ms)} · {t.llm_calls} LLM · {t.tool_calls} tools · ${t.cost_usd.toFixed(4)}
                </span>
                {t.outcome && (
                  <span className={`shrink-0 rounded px-1 text-[10px] ${OUTCOME_TONE[t.outcome] ?? "bg-slate-100 text-slate-600 dark:bg-slate-800"}`}>
                    {t.outcome.replaceAll("_", " ")}
                  </span>
                )}
              </div>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

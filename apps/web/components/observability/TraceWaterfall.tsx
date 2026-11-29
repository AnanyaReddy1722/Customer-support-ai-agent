"use client";

import { Bot, ChevronDown, ChevronRight, Cpu, Wrench } from "lucide-react";
import { useMemo, useState } from "react";

import type { SpanView, TraceDetail } from "@/lib/api";

const KIND = {
  node: { icon: Cpu, bar: "bg-slate-400", text: "text-slate-500" },
  llm: { icon: Bot, bar: "bg-indigo-500", text: "text-indigo-600 dark:text-indigo-400" },
  tool: { icon: Wrench, bar: "bg-emerald-500", text: "text-emerald-700 dark:text-emerald-400" },
} as const;

function depthOf(span: SpanView, byId: Map<string, SpanView>): number {
  let d = 0;
  let p = span.parent_id ? byId.get(span.parent_id) : undefined;
  while (p && d < 6) {
    d++;
    p = p.parent_id ? byId.get(p.parent_id) : undefined;
  }
  return d;
}

function fmt(ms: number) {
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(2)}s`;
}

function Json({ value }: { value: unknown }) {
  return (
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-2 font-mono text-[10.5px] leading-snug text-slate-700 dark:bg-slate-950 dark:text-slate-300">
      {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
    </pre>
  );
}

function Messages({ messages }: { messages: Array<{ role?: string; content?: unknown; tool_calls?: unknown }> }) {
  return (
    <div className="space-y-1">
      {messages.map((m, i) => (
        <div key={i} className="rounded border border-slate-200 dark:border-slate-800">
          <div className="border-b border-slate-200 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800">
            {m.role ?? "?"}
          </div>
          <Json value={m.content ?? m.tool_calls ?? ""} />
        </div>
      ))}
    </div>
  );
}

function SpanDetail({ span }: { span: SpanView }) {
  const a = span.attrs as Record<string, unknown>;
  const facts = [
    a.model && `model ${a.model}`,
    a.input_tokens != null && `${a.input_tokens} in`,
    a.output_tokens != null && `${a.output_tokens} out`,
    a.cost_usd != null && `$${Number(a.cost_usd).toFixed(5)}`,
    a.ttft_ms != null && `ttft ${fmt(Number(a.ttft_ms))}`,
    a.attempt != null && Number(a.attempt) > 1 && `attempt ${a.attempt}`,
    a.fallback === true && "FALLBACK",
    a.attempts != null && Number(a.attempts) > 1 && `${a.attempts} attempts`,
    a.error && `error: ${a.error}`,
  ].filter(Boolean);
  return (
    <div className="space-y-2 px-2 pb-2 text-[11px]">
      {facts.length > 0 && <div className="text-slate-500">{facts.join(" · ")}</div>}
      {Array.isArray(a.messages) && (
        <details>
          <summary className="cursor-pointer text-slate-600 dark:text-slate-300">
            Prompt ({(a.messages as unknown[]).length} messages)
          </summary>
          <Messages messages={a.messages as Array<{ role?: string; content?: unknown }>} />
        </details>
      )}
      {a.output != null && a.output !== "" && (
        <div>
          <div className="text-slate-500">Output</div>
          <Json value={a.output} />
        </div>
      )}
      {Array.isArray(a.tool_calls) && (a.tool_calls as unknown[]).length > 0 && (
        <div>
          <div className="text-slate-500">Tool calls requested</div>
          <Json value={a.tool_calls} />
        </div>
      )}
      {a.args != null && (
        <div>
          <div className="text-slate-500">Arguments</div>
          <Json value={a.args} />
        </div>
      )}
      {a.result != null && (
        <div>
          <div className="text-slate-500">Result</div>
          <Json value={a.result} />
        </div>
      )}
      {a.summary != null && a.summary !== "" && <div className="text-slate-500">→ {String(a.summary)}</div>}
      {a.error_message != null && <div className="text-rose-600">{String(a.error_message)}</div>}
    </div>
  );
}

/** Gantt-style view of one turn: nodes, LLM attempts and tool calls on a shared time axis. */
export function TraceWaterfall({ trace }: { trace: TraceDetail }) {
  const [open, setOpen] = useState<string | null>(null);
  const byId = useMemo(() => new Map(trace.spans.map((s) => [s.id, s])), [trace.spans]);
  const total = Math.max(trace.duration_ms, ...trace.spans.map((s) => s.start_ms + s.duration_ms), 1);

  return (
    <div className="space-y-0.5">
      <div className="flex justify-between text-[10px] text-slate-400">
        <span>0</span>
        {trace.ttft_ms != null && <span>first token {fmt(trace.ttft_ms)}</span>}
        <span>{fmt(total)}</span>
      </div>
      {trace.spans.map((s) => {
        const k = KIND[s.kind];
        const Icon = k.icon;
        const depth = depthOf(s, byId);
        const isOpen = open === s.id;
        return (
          <div key={s.id} className="rounded hover:bg-slate-50 dark:hover:bg-slate-900">
            <button className="flex w-full items-center gap-1.5 py-0.5 text-left" onClick={() => setOpen(isOpen ? null : s.id)}>
              <span style={{ width: depth * 10 }} className="shrink-0" />
              {isOpen ? <ChevronDown className="h-3 w-3 shrink-0" /> : <ChevronRight className="h-3 w-3 shrink-0" />}
              <Icon className={`h-3 w-3 shrink-0 ${k.text}`} />
              <span className={`w-36 shrink-0 truncate text-[11px] ${s.status === "error" ? "text-rose-600" : ""}`} title={s.name}>
                {s.name}
              </span>
              <span className="relative h-2.5 flex-1 rounded-sm bg-slate-100 dark:bg-slate-800">
                <span
                  className={`absolute top-0 h-2.5 rounded-sm ${s.status === "error" ? "bg-rose-500" : k.bar}`}
                  style={{
                    left: `${(s.start_ms / total) * 100}%`,
                    width: `${Math.max((s.duration_ms / total) * 100, 0.6)}%`,
                  }}
                />
              </span>
              <span className="w-12 shrink-0 text-right text-[10px] tabular-nums text-slate-500">{fmt(s.duration_ms)}</span>
            </button>
            {isOpen && <SpanDetail span={s} />}
          </div>
        );
      })}
    </div>
  );
}

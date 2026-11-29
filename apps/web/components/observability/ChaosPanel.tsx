"use client";

import { FlaskConical } from "lucide-react";

import type { ChaosConfig } from "@/lib/api";
import { useChat } from "@/store/chat";

const TOOLS = ["verify_customer", "search_policies", "get_billing_history", "issue_refund", "create_escalation_ticket"];

const LLM_FAULTS: Array<{ value: NonNullable<ChaosConfig["llm_fault"]>; label: string; hint: string }> = [
  { value: "none", label: "Healthy", hint: "Normal operation" },
  { value: "rate_limit", label: "Primary 429", hint: "Primary model rate-limited → retries with backoff, then the fallback model answers" },
  { value: "timeout", label: "Primary timeout", hint: "Primary model times out → fallback model answers" },
  { value: "outage", label: "Full outage", hint: "Every model fails on the agent call → error card; clear it and hit Retry to resume from the checkpoint" },
];

/** Fault injection for demos. Sent per request as the x-chaos header; the API honours it
 * only when CHAOS_ENABLED=true, and it only affects the requesting session's own turns. */
export function ChaosPanel() {
  const raw = useChat((s) => s.chaos);
  const chaos: ChaosConfig = raw ?? {};
  const setChaos = useChat((s) => s.setChaos);

  const update = (patch: Partial<ChaosConfig>) => {
    const next: ChaosConfig = { ...chaos, ...patch };
    const active =
      (next.llm_fault && next.llm_fault !== "none") ||
      Object.keys(next.fail_tools ?? {}).length > 0 ||
      (next.slow_retrieval_ms ?? 0) > 0;
    setChaos(active ? next : null);
  };

  const setTool = (tool: string, mode: "off" | "once" | "always") => {
    const fail = { ...(chaos.fail_tools ?? {}) };
    if (mode === "off") delete fail[tool];
    else fail[tool] = mode;
    update({ fail_tools: fail });
  };

  return (
    <div className="space-y-4 text-xs">
      <p className="flex gap-1.5 text-slate-500">
        <FlaskConical className="h-4 w-4 shrink-0 text-amber-500" />
        Inject failures into your own next requests to see retries, model fallback and recovery. Watch the step timeline and the
        Observability tab.
      </p>

      <section>
        <h3 className="mb-1.5 font-semibold text-slate-600 dark:text-slate-300">LLM provider</h3>
        <div className="grid grid-cols-2 gap-1">
          {LLM_FAULTS.map((f) => (
            <button
              key={f.value}
              title={f.hint}
              onClick={() => update({ llm_fault: f.value })}
              className={`rounded-md px-2 py-1.5 ring-1 ${
                (chaos.llm_fault ?? "none") === f.value
                  ? f.value === "none"
                    ? "bg-emerald-50 ring-emerald-300 dark:bg-emerald-500/10"
                    : "bg-amber-50 ring-amber-400 dark:bg-amber-500/10"
                  : "ring-slate-200 hover:bg-slate-50 dark:ring-slate-700 dark:hover:bg-slate-900"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </section>

      <section>
        <h3 className="mb-1.5 font-semibold text-slate-600 dark:text-slate-300">Tool failures</h3>
        <table className="w-full">
          <tbody>
            {TOOLS.map((t) => {
              const mode = chaos.fail_tools?.[t] ?? "off";
              return (
                <tr key={t}>
                  <td className="py-0.5 font-mono text-[10.5px]">{t}</td>
                  <td className="py-0.5 text-right">
                    <div className="inline-flex rounded-md ring-1 ring-slate-200 dark:ring-slate-700">
                      {(["off", "once", "always"] as const).map((m) => (
                        <button
                          key={m}
                          onClick={() => setTool(t, m)}
                          title={m === "once" ? "First attempt fails, the retry succeeds" : m === "always" ? "Every attempt fails" : "Healthy"}
                          className={`px-1.5 py-0.5 text-[10.5px] ${
                            mode === m ? (m === "off" ? "bg-slate-200 dark:bg-slate-700" : "bg-amber-200 dark:bg-amber-500/30") : ""
                          }`}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>

      <section>
        <h3 className="mb-1.5 font-semibold text-slate-600 dark:text-slate-300">Slow knowledge base</h3>
        <input
          type="range"
          min={0}
          max={5000}
          step={500}
          value={chaos.slow_retrieval_ms ?? 0}
          onChange={(e) => update({ slow_retrieval_ms: Number(e.target.value) })}
          className="w-full accent-amber-500"
          aria-label="Retrieval delay"
        />
        <div className="text-slate-500">+{chaos.slow_retrieval_ms ?? 0}ms per search</div>
      </section>

      {raw && (
        <button onClick={() => setChaos(null)} className="w-full rounded-md bg-slate-800 py-1.5 text-white hover:bg-slate-700 dark:bg-slate-200 dark:text-slate-900">
          Reset to healthy
        </button>
      )}
    </div>
  );
}

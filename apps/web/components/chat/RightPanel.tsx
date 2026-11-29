"use client";

import { Activity, FlaskConical, Users } from "lucide-react";
import { useState } from "react";

import { ChaosPanel } from "@/components/observability/ChaosPanel";
import { ObservabilityPanel } from "@/components/observability/ObservabilityPanel";
import { useChat } from "@/store/chat";

import { DemoPanel } from "./DemoPanel";

type Tab = "demo" | "observability" | "chaos";

const TABS: Array<{ id: Tab; label: string; icon: typeof Users }> = [
  { id: "demo", label: "Demo", icon: Users },
  { id: "observability", label: "Observability", icon: Activity },
  { id: "chaos", label: "Chaos", icon: FlaskConical },
];

export function RightPanel({ onPick }: { onPick: (text: string) => void }) {
  const [tab, setTab] = useState<Tab>("demo");
  const chaosOn = useChat((s) => s.chaos !== null);
  return (
    <aside
      className={`hidden shrink-0 flex-col border-l border-slate-200 lg:flex dark:border-slate-800 ${
        tab === "observability" ? "w-[26rem]" : "w-80"
      }`}
    >
      <div className="flex border-b border-slate-200 dark:border-slate-800" role="tablist">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={`flex flex-1 items-center justify-center gap-1.5 border-b-2 py-2.5 text-xs font-medium ${
              tab === id
                ? "border-indigo-600 text-indigo-700 dark:text-indigo-300"
                : "border-transparent text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
            {id === "chaos" && chaosOn && <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-y-auto p-4">
        {tab === "demo" && <DemoPanel onPick={onPick} />}
        {tab === "observability" && <ObservabilityPanel />}
        {tab === "chaos" && <ChaosPanel />}
      </div>
    </aside>
  );
}

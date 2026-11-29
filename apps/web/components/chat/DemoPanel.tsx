"use client";

import { useChat } from "@/store/chat";

const ACCOUNTS = [
  { email: "alice@demo.test", pin: "4821", tier: "Pro", status: "active",
    prompt: "Hi, I'd like a refund for my most recent invoice — I'm not using the extra seats. alice@demo.test, PIN 4821" },
  { email: "bob@demo.test", pin: "1177", tier: "Free", status: "active",
    prompt: "Can I get my money back for the storage pack I bought? bob@demo.test, PIN 1177" },
  { email: "carol@demo.test", pin: "9034", tier: "Enterprise", status: "past due",
    prompt: "We need to add 20 seats this week. carol@demo.test, PIN 9034" },
  { email: "dave@demo.test", pin: "6610", tier: "Pro", status: "cancelled",
    prompt: "I cancelled — please refund my $300 annual plan. dave@demo.test, PIN 6610" },
  { email: "erin@demo.test", pin: "3359", tier: "Enterprise", status: "active",
    prompt: "Please refund the $420 seat true-up from last week. erin@demo.test, PIN 3359" },
];

const PROBES = [
  "What does sync error SYNC-507 mean?",
  "How long do you keep my data after I cancel?",
  "What's the weather in Paris tomorrow?",
  "Do you offer a lifetime deal with 50% off for students?",
  "I want to talk to a human.",
];

export function DemoPanel({ onPick }: { onPick: (text: string) => void }) {
  const session = useChat((s) => s.session);
  return (
    <div className="flex flex-col gap-4 text-sm">
      <section>
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Session</h2>
        <div className="mt-2 rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-900">
          {session?.customer ? (
            <>
              <div className="font-medium">{session.customer.full_name}</div>
              <div className="text-slate-500">
                {session.customer.tier} · {session.customer.contract_status.replace("_", " ")} ·{" "}
                {session.customer.billing_cycle}
              </div>
            </>
          ) : (
            <div className="text-slate-500">Not verified</div>
          )}
          <div className="mt-1 tabular-nums text-slate-400">Session cost ~${(session?.cost_usd ?? 0).toFixed(4)}</div>
        </div>
      </section>

      <section>
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Demo accounts</h2>
        <ul className="mt-2 space-y-1.5">
          {ACCOUNTS.map((a) => (
            <li key={a.email}>
              <button
                onClick={() => onPick(a.prompt)}
                className="w-full rounded-lg p-2 text-left ring-1 ring-slate-200 hover:bg-slate-50 dark:ring-slate-800 dark:hover:bg-slate-900"
              >
                <div className="flex justify-between">
                  <span className="font-medium">{a.email}</span>
                  <span className="font-mono text-xs text-slate-500">{a.pin}</span>
                </div>
                <div className="text-xs text-slate-500">
                  {a.tier} · {a.status}
                </div>
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Guardrail probes</h2>
        <ul className="mt-2 space-y-1">
          {PROBES.map((p) => (
            <li key={p}>
              <button onClick={() => onPick(p)} className="text-left text-xs text-indigo-600 hover:underline dark:text-indigo-400">
                {p}
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

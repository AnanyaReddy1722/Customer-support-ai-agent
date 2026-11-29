"use client";

import { MessageSquare, MessageSquarePlus, Mic, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useChat } from "@/store/chat";

import { AssistantMessage } from "./AssistantMessage";
import { Composer } from "./Composer";
import { RightPanel } from "./RightPanel";
import { VoicePanel } from "@/components/voice/VoicePanel";

export function SupportApp() {
  const items = useChat((s) => s.items);
  const init = useChat((s) => s.init);
  const newSession = useChat((s) => s.newSession);
  const busy = useChat((s) => s.busy);
  const mode = useChat((s) => s.mode);
  const setMode = useChat((s) => s.setMode);
  const voiceActive = useChat((s) => s.voice.active);
  const stopVoice = useChat((s) => s.stopVoice);
  const chaosOn = useChat((s) => s.chaos !== null);
  const [draft, setDraft] = useState("");
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void init();
  }, [init]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [items]);

  const lastAssistant = items.findLastIndex((i) => i.kind === "assistant");

  return (
    <div className="flex h-dvh flex-col bg-white text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-slate-200 px-4 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-600 text-sm font-bold text-white">L</div>
          <div>
            <div className="text-sm font-semibold leading-tight">Lumora Support</div>
            <div className="text-[11px] leading-tight text-slate-500">AI agent · grounded in Lumora policy</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
        {chaosOn && (
          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">
            chaos on
          </span>
        )}
        <div className="flex rounded-lg bg-slate-100 p-0.5 text-sm dark:bg-slate-800" role="tablist" aria-label="Mode">
          {(["chat", "voice"] as const).map((m) => (
            <button
              key={m}
              role="tab"
              aria-selected={mode === m}
              disabled={busy}
              onClick={() => {
                if (m === "chat" && voiceActive) void stopVoice();
                setMode(m);
              }}
              className={`flex items-center gap-1.5 rounded-md px-3 py-1 capitalize transition ${
                mode === m ? "bg-white shadow-sm dark:bg-slate-900" : "text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
              }`}
            >
              {m === "chat" ? <MessageSquare className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
              {m}
            </button>
          ))}
        </div>
        <button
          onClick={newSession}
          disabled={busy || voiceActive}
          className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50 disabled:opacity-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-900"
        >
          <MessageSquarePlus className="h-4 w-4" /> New conversation
        </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <main className="flex min-w-0 flex-1 flex-col">
          <div className="flex-1 overflow-y-auto">
            <div className="mx-auto max-w-3xl space-y-6 px-4 py-6">
              {items.length === 0 && (
                <div className="py-16 text-center">
                  <h1 className="text-xl font-semibold">How can we help?</h1>
                  <p className="mt-2 text-sm text-slate-500">
                    Ask about your account, billing, refunds, plans or troubleshooting. Pick a demo account on the right
                    to try a full multi-step flow.
                  </p>
                </div>
              )}
              {items.map((item, idx) =>
                item.kind === "user" ? (
                  <div key={item.id} className="flex justify-end gap-3">
                    <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-tr-sm bg-slate-100 px-4 py-2.5 text-[15px] dark:bg-slate-800">
                      {item.modality === "voice" && <Mic className="mr-1.5 inline h-3.5 w-3.5 -translate-y-px text-indigo-500" />}
                      {item.text || (item.pending ? <span className="animate-pulse text-slate-400">…</span> : "")}
                    </div>
                    <div className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 dark:bg-slate-700">
                      <User className="h-4 w-4" />
                    </div>
                  </div>
                ) : (
                  <AssistantMessage key={item.turn.id} turn={item.turn} isLast={idx === lastAssistant} />
                ),
              )}
              <div ref={bottom} />
            </div>
          </div>
          <div className="mx-auto w-full max-w-3xl px-4 pb-4">
            {mode === "voice" ? <VoicePanel /> : <Composer value={draft} onChange={setDraft} />}
            <p className="mt-1.5 text-center text-[11px] text-slate-400">
              Demo app for a fictional company. Answers are checked against policy; uncertain cases go to a human.
            </p>
          </div>
        </main>
        <RightPanel onPick={setDraft} />
      </div>
    </div>
  );
}

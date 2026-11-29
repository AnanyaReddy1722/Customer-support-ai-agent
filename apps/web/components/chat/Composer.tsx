"use client";

import { ArrowUp } from "lucide-react";
import { useEffect, useRef } from "react";

import { useChat } from "@/store/chat";

/** Controlled by the parent so demo prompts can prefill it without effect-driven state. */
export function Composer({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const busy = useChat((s) => s.busy);
  const send = useChat((s) => s.send);
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [value]);

  const submit = () => {
    if (!value.trim() || busy) return;
    void send(value);
    onChange("");
  };

  return (
    <div className="flex items-end gap-2 rounded-2xl border border-slate-200 bg-white p-2 shadow-sm focus-within:border-indigo-400 dark:border-slate-700 dark:bg-slate-900">
      <textarea
        ref={ref}
        rows={1}
        value={value}
        maxLength={4000}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder="Ask about billing, refunds, plans or troubleshooting…"
        className="max-h-44 flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none placeholder:text-slate-400"
        aria-label="Message"
      />
      <button
        onClick={submit}
        disabled={busy || !value.trim()}
        aria-label="Send"
        className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white transition hover:bg-indigo-700 disabled:bg-slate-300 dark:disabled:bg-slate-700"
      >
        <ArrowUp className="h-4 w-4" />
      </button>
    </div>
  );
}

"use client";

import { Mic, MicOff, PhoneOff } from "lucide-react";
import { useEffect, useState } from "react";

import type { VoiceState } from "@/lib/realtime";
import { useChat } from "@/store/chat";

import { Waveform } from "./Waveform";

const LABEL: Record<VoiceState, string> = {
  idle: "Voice off",
  connecting: "Connecting…",
  listening: "Listening",
  user_speaking: "You're speaking",
  thinking: "Thinking…",
  tool_running: "Checking your account…",
  speaking: "Agent speaking — just talk to interrupt",
  interrupted: "Interrupted — go ahead",
  error: "Voice unavailable",
};

const DOT: Record<VoiceState, string> = {
  idle: "bg-slate-400",
  connecting: "bg-amber-400 animate-pulse",
  listening: "bg-emerald-500",
  user_speaking: "bg-indigo-500 animate-pulse",
  thinking: "bg-amber-500 animate-pulse",
  tool_running: "bg-amber-500 animate-pulse",
  speaking: "bg-emerald-500 animate-pulse",
  interrupted: "bg-rose-500",
  error: "bg-rose-500",
};

function Timer({ since, limit }: { since?: number; limit: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, []);
  const s = since ? Math.max(0, Math.floor((now - since) / 1000)) : 0;
  const fmt = (n: number) => `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`;
  return (
    <span className="tabular-nums">
      {fmt(s)} / {fmt(limit)}
    </span>
  );
}

export function VoicePanel() {
  const voice = useChat((s) => s.voice);
  const stopVoice = useChat((s) => s.stopVoice);
  const toggleMute = useChat((s) => s.toggleMute);
  const startVoice = useChat((s) => s.startVoice);
  const setMode = useChat((s) => s.setMode);
  const live = voice.active && voice.state !== "connecting" && voice.state !== "error";

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900" aria-live="polite">
      <div className="flex items-center justify-between text-xs">
        <div className="flex items-center gap-2 font-medium">
          <span className={`h-2 w-2 rounded-full ${DOT[voice.state]}`} />
          {LABEL[voice.state]}
        </div>
        <div className="flex items-center gap-3 text-slate-500">
          {voice.lastLatencyMs != null && <span title="End of your speech → first audio">⚡ {Math.round(voice.lastLatencyMs)}ms</span>}
          <span className="tabular-nums">~${voice.costUsd.toFixed(4)}</span>
          {voice.active && <Timer since={voice.startedAt} limit={300} />}
        </div>
      </div>

      <Waveform mic={voice.client?.micAnalyser} out={voice.client?.outAnalyser} active={live && !voice.muted} />

      <div className="flex items-center justify-between gap-2">
        <div className="flex gap-3 text-[11px] text-slate-500">
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-indigo-500" /> You</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-emerald-500" /> Agent</span>
        </div>
        {voice.active ? (
          <div className="flex gap-2">
            <button
              onClick={toggleMute}
              className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm ring-1 ring-slate-300 hover:bg-slate-50 dark:ring-slate-600 dark:hover:bg-slate-800"
              aria-pressed={voice.muted}
            >
              {voice.muted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
              {voice.muted ? "Unmute" : "Mute"}
            </button>
            <button
              onClick={() => void stopVoice()}
              className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-rose-700"
            >
              <PhoneOff className="h-4 w-4" /> End call
            </button>
          </div>
        ) : (
          <div className="flex gap-2">
            <button onClick={() => setMode("chat")} className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-slate-300 dark:ring-slate-600">
              Back to chat
            </button>
            <button
              onClick={() => void startVoice()}
              className="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
            >
              <Mic className="h-4 w-4" /> {voice.error ? "Try again" : "Start call"}
            </button>
          </div>
        )}
      </div>
      {voice.error && <p className="mt-2 text-xs text-rose-600">{voice.error}</p>}
    </div>
  );
}

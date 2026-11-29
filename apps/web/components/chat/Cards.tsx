"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, LifeBuoy, RotateCw, ShieldCheck, ShieldAlert, XCircle } from "lucide-react";

import type { ConfidenceReport, ProposedAction, Ticket } from "@/lib/api";

export function ConfidenceBadge({ report }: { report: ConfidenceReport }) {
  const tone =
    report.decision === "out_of_scope"
      ? "bg-slate-100 text-slate-600 ring-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700"
      : report.decision === "answer"
      ? "bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:ring-emerald-500/30"
      : report.decision === "answer_with_caveat"
        ? "bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-500/30"
        : "bg-rose-50 text-rose-700 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/30";
  const label = {
    answer: "Grounded",
    answer_with_caveat: "Low confidence",
    escalate: "Escalated",
    out_of_scope: "Out of scope",
  }[report.decision];
  const parts = [
    report.retrieval != null ? `retrieval ${report.retrieval.toFixed(2)}` : "retrieval n/a",
    `grounding ${report.grounding.toFixed(2)}`,
    `intent ${report.intent.toFixed(2)}`,
  ];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${tone}`}
      title={`${report.explanation}\n${parts.join(" · ")}${
        report.unsupported_claims.length ? `\nUnsupported: ${report.unsupported_claims.join("; ")}` : ""
      }`}
    >
      {report.decision === "answer" ? <ShieldCheck className="h-3 w-3" /> : <ShieldAlert className="h-3 w-3" />}
      {label}
      {report.decision !== "out_of_scope" && ` · ${report.combined.toFixed(2)}`}
    </span>
  );
}

export function ConfirmCard({
  action,
  state,
  disabled,
  onDecide,
}: {
  action: ProposedAction;
  state: "pending" | "approved" | "declined";
  disabled: boolean;
  onDecide: (approved: boolean) => void;
}) {
  return (
    <div className="mt-3 rounded-lg border border-indigo-200 bg-indigo-50/60 p-3 dark:border-indigo-500/30 dark:bg-indigo-500/10">
      <div className="text-xs font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
        Confirm action
      </div>
      <div className="mt-1 text-sm font-medium">{action.summary}</div>
      <div className="mt-1 flex items-start gap-1 text-xs text-slate-600 dark:text-slate-400">
        <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
        {action.policy_note}
      </div>
      {state === "pending" ? (
        <div className="mt-3 flex gap-2">
          <button
            disabled={disabled}
            onClick={() => onDecide(true)}
            className="rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            Confirm
          </button>
          <button
            disabled={disabled}
            onClick={() => onDecide(false)}
            className="rounded-md px-3 py-1.5 text-sm font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-white disabled:opacity-50 dark:text-slate-200 dark:ring-slate-600 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
        </div>
      ) : (
        <div className="mt-2 flex items-center gap-1 text-xs font-medium">
          {state === "approved" ? (
            <><CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> Confirmed</>
          ) : (
            <><XCircle className="h-3.5 w-3.5 text-slate-500" /> Cancelled</>
          )}
        </div>
      )}
    </div>
  );
}

export function EscalationCard({ ticket, reason }: { ticket: Ticket; reason: string }) {
  return (
    <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-sm dark:border-amber-500/30 dark:bg-amber-500/10">
      <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-amber-800 dark:text-amber-300">
        <LifeBuoy className="h-3.5 w-3.5" /> Handed to a human
      </div>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-slate-500">Ticket</dt>
        <dd className="font-mono font-semibold">{ticket.id}</dd>
        <dt className="text-slate-500">Team</dt>
        <dd>{ticket.team}</dd>
        <dt className="text-slate-500">Priority</dt>
        <dd className="capitalize">{ticket.priority}</dd>
        <dt className="text-slate-500">First response</dt>
        <dd>{ticket.first_response_target}</dd>
        <dt className="text-slate-500">Why</dt>
        <dd>{reason}</dd>
      </dl>
    </div>
  );
}

function useCountdown(until?: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!until || until <= Date.now()) return;
    const t = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(t);
  }, [until]);
  return until ? Math.max(0, Math.ceil((until - now) / 1000)) : 0;
}

export function ErrorCard({
  message,
  retryable,
  disabled,
  retryAt,
  onRetry,
}: {
  message: string;
  retryable: boolean;
  disabled: boolean;
  retryAt?: number;
  onRetry: () => void;
}) {
  const wait = useCountdown(retryAt);
  return (
    <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-sm dark:border-rose-500/30 dark:bg-rose-500/10">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
      <div className="flex-1">
        <div>{message}</div>
        {retryable && (
          <button
            disabled={disabled || wait > 0}
            onClick={onRetry}
            className="mt-2 inline-flex items-center gap-1 rounded-md bg-white px-2.5 py-1 text-xs font-medium ring-1 ring-rose-300 hover:bg-rose-50 disabled:opacity-50 dark:bg-slate-900"
          >
            <RotateCw className="h-3 w-3" /> {wait > 0 ? `Retry in ${wait}s` : "Retry from where it stopped"}
          </button>
        )}
      </div>
    </div>
  );
}

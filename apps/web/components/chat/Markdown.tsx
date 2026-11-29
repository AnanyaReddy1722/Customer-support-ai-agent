"use client";

import ReactMarkdown from "react-markdown";

import type { CitationInfo } from "@/store/chat";

const REF = /\[ref:([^\]\s]+)\]/g;

/** Turn `[ref:chunk-id]` markers into numbered links the renderer shows as chips. */
function linkRefs(text: string): { md: string; order: string[] } {
  const order: string[] = [];
  const md = text.replace(REF, (_, id: string) => {
    if (!order.includes(id)) order.push(id);
    return `[${order.indexOf(id) + 1}](#ref:${id})`;
  });
  return { md, order };
}

export function stripRefs(text: string): string {
  return text.replace(REF, "").replace(/\s+([.,;:!?])/g, "$1");
}

export function Markdown({
  text,
  citations,
}: {
  text: string;
  citations: Record<string, CitationInfo>;
}) {
  const { md } = linkRefs(text);
  return (
    <ReactMarkdown
      components={{
        a: ({ href, children }) => {
          if (href?.startsWith("#ref:")) {
            const id = href.slice(5);
            const c = citations[id];
            return (
              <span
                className="ml-0.5 inline-flex h-4 min-w-4 -translate-y-0.5 cursor-help items-center justify-center rounded bg-indigo-100 px-1 align-middle text-[10px] font-semibold text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300"
                title={c ? `${c.sectionPath}\nsimilarity ${c.similarity.toFixed(2)}` : id}
              >
                {children}
              </span>
            );
          }
          return (
            <a href={href} target="_blank" rel="noreferrer" className="text-indigo-600 underline">
              {children}
            </a>
          );
        },
        p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
        ul: ({ children }) => <ul className="mb-2 ml-5 list-disc space-y-1">{children}</ul>,
        ol: ({ children }) => <ol className="mb-2 ml-5 list-decimal space-y-1">{children}</ol>,
        strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
        code: ({ children }) => (
          <code className="rounded bg-black/5 px-1 py-0.5 font-mono text-[0.85em] dark:bg-white/10">{children}</code>
        ),
      }}
    >
      {md}
    </ReactMarkdown>
  );
}

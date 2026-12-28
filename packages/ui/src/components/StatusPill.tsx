import type { ReactNode } from "react";

import { cn } from "../lib/cn";

export type StatusTone = "online" | "offline" | "checking";

const tones: Record<StatusTone, string> = {
  online: "border-sage/40 text-sage",
  offline: "border-danger/40 text-danger",
  checking: "border-moon/40 text-moon",
};

const dots: Record<StatusTone, string> = {
  online: "bg-sage",
  offline: "bg-danger",
  checking: "bg-moon motion-safe:animate-pulse",
};

export interface StatusPillProps {
  tone: StatusTone;
  children: ReactNode;
  className?: string;
}

export function StatusPill({ tone, children, className }: StatusPillProps) {
  return (
    <span
      role="status"
      aria-live="polite"
      className={cn(
        "inline-flex items-center gap-2 rounded-full border bg-surface/70 px-3 py-1.5",
        "font-mono text-[0.65rem] uppercase tracking-[0.18em]",
        tones[tone],
        className,
      )}
    >
      <span aria-hidden="true" className={cn("size-1.5 rounded-full", dots[tone])} />
      {children}
    </span>
  );
}

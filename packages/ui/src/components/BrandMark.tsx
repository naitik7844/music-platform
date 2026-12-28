import { cn } from "../lib/cn";

export interface BrandMarkProps {
  compact?: boolean;
  className?: string;
}

export function BrandMark({ compact = false, className }: BrandMarkProps) {
  return (
    <span className={cn("inline-flex shrink-0 items-center gap-3", className)}>
      <svg viewBox="0 0 36 36" className="size-9 shrink-0" aria-hidden="true">
        <circle cx="18" cy="18" r="16.5" className="fill-none stroke-paper/80" strokeWidth="1.5" />
        <circle cx="18" cy="18" r="10" className="fill-none stroke-paper/25" strokeWidth="1.5" />
        <path
          d="M18 1.5a16.5 16.5 0 0 1 14.3 8.25"
          className="fill-none stroke-accent"
          strokeWidth="3"
          strokeLinecap="round"
        />
        <circle cx="18" cy="18" r="3.2" className="fill-accent" />
      </svg>
      <span className="flex flex-col whitespace-nowrap leading-none">
        <span className="font-display text-[1.35rem] font-semibold italic tracking-[-0.02em] text-paper">
          Music Platform
        </span>
        {!compact ? (
          <span className="mt-1.5 font-mono text-[0.58rem] uppercase tracking-[0.22em] text-muted">
            Open catalogue · Vol. 01
          </span>
        ) : null}
      </span>
    </span>
  );
}

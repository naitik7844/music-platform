import { cn } from "../lib/cn";

export interface RecordArtworkProps {
  className?: string;
}

export function RecordArtwork({ className }: RecordArtworkProps) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "relative aspect-square w-full overflow-hidden rounded-[2.25rem] border border-line bg-surface",
        className,
      )}
    >
      <div className="blueprint-grid absolute inset-0 opacity-80" />

      <div className="absolute left-5 right-5 top-5 flex items-center justify-between font-mono text-[0.6rem] uppercase tracking-[0.2em] text-muted">
        <span>MP—001 / LP</span>
        <span>Open catalogue</span>
      </div>

      <div className="absolute inset-x-0 top-[16%] flex justify-center">
        <div className="vinyl-grooves mp-disc-spin relative aspect-square w-[64%] rounded-full border border-paper/10 shadow-[0_36px_70px_rgba(0,0,0,0.55)]">
          <div className="absolute inset-[4.5%] rounded-full border border-paper/[0.06]" />
          <div className="absolute inset-[14%] rounded-full border border-paper/[0.05]" />
          <div className="absolute inset-[25%] rounded-full border border-paper/[0.05]" />

          <div className="absolute inset-[34%] flex items-center justify-center rounded-full bg-accent text-accent-ink shadow-[0_0_0_6px_rgba(12,13,16,0.9)]">
            <div className="flex flex-col items-center leading-none">
              <span className="font-mono text-[0.5rem] font-medium uppercase tracking-[0.2em] opacity-70">
                Side
              </span>
              <span className="font-display text-2xl font-semibold italic">A</span>
              <span className="mt-0.5 font-mono text-[0.45rem] uppercase tracking-[0.18em] opacity-70">
                33⅓ rpm
              </span>
            </div>
          </div>

          <div className="absolute left-1/2 top-1/2 size-[3%] -translate-x-1/2 -translate-y-1/2 rounded-full bg-ink" />
          <div className="absolute left-[14%] top-[16%] size-[22%] rounded-full border-t border-l border-paper/20" />
        </div>
      </div>

      <div className="absolute bottom-5 left-5 right-5 flex items-end justify-between gap-4">
        <div>
          <p className="font-display text-[clamp(1.7rem,3vw,2.35rem)] font-medium italic leading-none tracking-[-0.02em] text-paper">
            Sound, openly.
          </p>
          <p className="mt-2 font-mono text-[0.6rem] uppercase tracking-[0.2em] text-muted">
            Streaming soon · Downloads by licence
          </p>
        </div>
        <span className="shrink-0 rounded-full border border-accent/40 px-2.5 py-1 font-mono text-[0.58rem] uppercase tracking-[0.16em] text-accent">
          CC · PD
        </span>
      </div>
    </div>
  );
}

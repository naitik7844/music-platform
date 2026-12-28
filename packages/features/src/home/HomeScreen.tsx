"use client";

import { useEffect, useState, type ReactNode } from "react";

import { createApiClient, type HealthResponse } from "@music-platform/api-client";
import {
  BrandMark,
  ButtonLink,
  RecordArtwork,
  StatusPill,
  cn,
  type StatusTone,
} from "@music-platform/ui";

export interface HomeScreenProps {
  apiBaseUrl: string;
}

type ConnectionState =
  | { status: "checking" }
  | { status: "online"; health: HealthResponse }
  | { status: "offline" };

const principles = [
  {
    index: "01",
    title: "Openly licensed, end to end",
    body: "Only music whose licence clearly allows streaming enters the catalogue. Every download is checked against the same record.",
  },
  {
    index: "02",
    title: "Built for real listening",
    body: "A persistent player, queues that behave the same on every device, and offline downloads on desktop and mobile.",
  },
  {
    index: "03",
    title: "No black boxes",
    body: "Open source, portable libraries, and public attribution. The catalogue is curated in the open, with its licence evidence attached.",
  },
] as const;

const steps = [
  {
    index: "01",
    title: "Find",
    body: "Curators search approved open-music providers through official APIs.",
  },
  {
    index: "02",
    title: "Verify",
    body: "The licence gate records creator, source, terms, and download permission.",
  },
  {
    index: "03",
    title: "Process",
    body: "Sandboxed workers produce adaptive streams, waveforms, and download files.",
  },
  {
    index: "04",
    title: "Listen",
    body: "One shared API feeds the web, desktop, and mobile listening rooms.",
  },
] as const;

type RoadmapState = "live" | "next" | "queued";

const roadmap: ReadonlyArray<{
  phase: string;
  title: string;
  body: string;
  state: RoadmapState;
}> = [
  {
    phase: "01",
    title: "Foundation",
    body: "Monorepo, API skeleton, three client shells, local infrastructure, and CI.",
    state: "live",
  },
  {
    phase: "02",
    title: "Catalogue engine",
    body: "Source adapters, licence gate, Curator Desk, import pipeline, and audio processing.",
    state: "next",
  },
  {
    phase: "03",
    title: "Listening room",
    body: "Streaming playback, search, artist and release pages, likes, follows, and synced progress.",
    state: "queued",
  },
  {
    phase: "04",
    title: "Everywhere",
    body: "Collaborative playlists, desktop packaging, mobile apps, and licence-gated downloads.",
    state: "queued",
  },
  {
    phase: "05",
    title: "Public release",
    body: "Security hardening, deployment, documentation, and the first open-source release.",
    state: "queued",
  },
];

const stateLabels: Record<RoadmapState, string> = {
  live: "Live",
  next: "Next",
  queued: "Queued",
};

const stateClasses: Record<RoadmapState, string> = {
  live: "border-sage/50 bg-sage/10 text-sage",
  next: "border-moon/40 bg-moon/10 text-moon",
  queued: "border-line text-muted",
};

function docsUrlFor(apiBaseUrl: string): string {
  return `${apiBaseUrl.replace(/\/api\/v1\/?$/, "")}/docs`;
}

function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <p className="font-mono text-[0.66rem] uppercase tracking-[0.24em] text-accent">{children}</p>
  );
}

function connectionCopy(state: ConnectionState): {
  tone: StatusTone;
  pill: string;
  title: string;
  detail: string;
} {
  if (state.status === "online") {
    return {
      tone: "online",
      pill: "API online",
      title: "Connected",
      detail: `FastAPI · ${state.health.environment} · v${state.health.version}`,
    };
  }

  if (state.status === "offline") {
    return {
      tone: "offline",
      pill: "API offline",
      title: "Not reachable",
      detail: "The API did not answer. It may be restarting or unreachable.",
    };
  }

  return {
    tone: "checking",
    pill: "Checking API",
    title: "Checking connection",
    detail: "Looking for the FastAPI service…",
  };
}

export function HomeScreen({ apiBaseUrl }: HomeScreenProps) {
  const [connection, setConnection] = useState<ConnectionState>({ status: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    const client = createApiClient({ baseUrl: apiBaseUrl });

    client
      .health(controller.signal)
      .then((health) => {
        if (!controller.signal.aborted) {
          setConnection({ status: "online", health });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setConnection({ status: "offline" });
        }
      });

    return () => controller.abort();
  }, [apiBaseUrl]);

  const apiStatus = connectionCopy(connection);
  const docsUrl = docsUrlFor(apiBaseUrl);

  return (
    <div id="top" className="min-h-screen bg-ink text-paper">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded-full focus:bg-accent focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-accent-ink"
      >
        Skip to content
      </a>

      <header className="sticky top-0 z-30 border-b border-line/70 bg-ink/90 backdrop-blur-sm">
        <div className="mx-auto flex h-20 max-w-7xl items-center justify-between gap-6 px-5 sm:px-8 lg:px-12">
          <a
            href="#top"
            aria-label="Music Platform — back to top"
            className="rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent"
          >
            <BrandMark compact className="sm:hidden" />
            <BrandMark className="hidden sm:inline-flex" />
          </a>

          <nav aria-label="Page sections" className="hidden items-center gap-8 md:flex">
            <a href="#idea" className="text-sm font-medium text-muted transition-colors hover:text-paper">
              The idea
            </a>
            <a href="#how" className="text-sm font-medium text-muted transition-colors hover:text-paper">
              How it works
            </a>
            <a href="#roadmap" className="text-sm font-medium text-muted transition-colors hover:text-paper">
              Roadmap
            </a>
          </nav>

          <StatusPill tone={apiStatus.tone} className="shrink-0">
            {apiStatus.pill}
          </StatusPill>
        </div>
      </header>

      <main id="main">
        <section className="relative overflow-hidden border-b border-line/70">
          <div className="blueprint-grid pointer-events-none absolute inset-0 opacity-50" />

          <div className="relative mx-auto grid max-w-7xl gap-14 px-5 pb-20 pt-14 sm:px-8 sm:pt-20 lg:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)] lg:items-center lg:gap-16 lg:px-12 lg:pb-28 lg:pt-24">
            <div>
              <div className="flex items-center gap-3">
                <span aria-hidden="true" className="h-px w-8 bg-accent" />
                <Eyebrow>Open-licensed music, built in the open</Eyebrow>
              </div>

              <h1 className="mt-7 max-w-3xl font-display text-[clamp(3rem,6.4vw,5.7rem)] font-medium leading-[0.93] tracking-[-0.045em] text-paper">
                A listening room for music that{" "}
                <em className="font-light not-italic text-accent">
                  <span className="italic">belongs to everyone.</span>
                </em>
              </h1>

              <p className="mt-7 max-w-xl text-base leading-7 text-muted sm:text-lg sm:leading-8">
                Music Platform is an open-source streaming service for Creative Commons and
                public-domain music. Real songs, clear licences, full attribution — on the web,
                desktop, and mobile.
              </p>

              <div className="mt-9 flex flex-wrap items-center gap-3">
                <ButtonLink href="#roadmap" size="lg">
                  See the roadmap
                  <span aria-hidden="true">↓</span>
                </ButtonLink>
                <ButtonLink
                  href={docsUrl}
                  target="_blank"
                  rel="noreferrer"
                  variant="secondary"
                  size="lg"
                >
                  API reference
                  <span aria-hidden="true">↗</span>
                </ButtonLink>
              </div>

              <p className="mt-6 font-mono text-[0.62rem] uppercase tracking-[0.2em] text-muted">
                Phase 01 live · Phase 02 — Catalogue engine — is next
              </p>
            </div>

            <div className="relative mx-auto mb-8 w-full max-w-[34rem] lg:mx-0 lg:mb-0 lg:justify-self-end">
              <div
                aria-hidden="true"
                className="absolute -inset-3 -z-10 rounded-[2.6rem] border border-line/70"
              />
              <RecordArtwork />

              <div className="absolute left-4 top-full mt-5 hidden rounded-2xl border border-line bg-surface-raised px-5 py-4 shadow-2xl shadow-black/40 sm:block">
                <p className="font-mono text-[0.6rem] uppercase tracking-[0.2em] text-muted">
                  Now pressing
                </p>
                <p className="mt-1.5 font-display text-xl italic text-paper">
                  The first open catalogue
                </p>
              </div>
            </div>
          </div>
        </section>

        <section aria-label="Project status" className="border-b border-line/70 bg-surface/40">
          <div className="mx-auto grid max-w-7xl divide-y divide-line/70 px-5 sm:px-8 lg:grid-cols-3 lg:divide-x lg:divide-y-0 lg:px-12">
            <div className="py-7 lg:pr-8">
              <p className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-muted">API</p>
              <p className="mt-3 font-display text-2xl italic text-paper">{apiStatus.title}</p>
              <p className="mt-2 text-sm leading-6 text-muted">{apiStatus.detail}</p>
            </div>

            <div className="py-7 lg:px-8">
              <p className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-muted">
                Catalogue
              </p>
              <p className="mt-3 font-display text-2xl italic text-paper">In preparation</p>
              <p className="mt-2 text-sm leading-6 text-muted">
                Curator imports and licence checks begin in the next phase.
              </p>
            </div>

            <div className="py-7 lg:pl-8">
              <p className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-muted">
                Clients
              </p>
              <p className="mt-3 font-display text-2xl italic text-paper">Web · Desktop · Mobile</p>
              <p className="mt-2 text-sm leading-6 text-muted">
                One shared API. Three ways to listen.
              </p>
            </div>
          </div>
        </section>

        <section id="idea" className="scroll-mt-24 py-24 sm:py-32">
          <div className="mx-auto max-w-7xl px-5 sm:px-8 lg:px-12">
            <div className="grid gap-10 lg:grid-cols-[0.8fr_1.2fr] lg:gap-16">
              <div>
                <Eyebrow>01 / The idea</Eyebrow>
                <h2 className="mt-5 max-w-xl font-display text-4xl font-medium leading-[1.02] tracking-[-0.035em] text-paper sm:text-5xl">
                  A streaming service that respects the people who make the music.
                </h2>
              </div>

              <div className="flex flex-col gap-7 lg:pt-1">
                <p className="text-lg leading-8 text-paper/85">
                  Most streaming catalogues are closed doors. This one starts from the opposite
                  premise: music that is already meant to be shared, collected, and heard in new
                  contexts deserves a home built with the same care as any flagship player.
                </p>
                <p className="text-base leading-7 text-muted">
                  We do not mirror commercial catalogues. Curators import openly licensed music
                  through approved provider APIs, verify every licence, and attach the evidence
                  before anything is published. No grey areas, no mystery files.
                </p>
                <blockquote className="border-l-2 border-accent pl-6 font-display text-2xl italic leading-snug text-paper sm:text-3xl">
                  “Every track carries its creator, its source, its licence — and the changes we
                  made to stream it.”
                </blockquote>
              </div>
            </div>

            <div className="mt-16 grid divide-y divide-line border-t border-line md:grid-cols-3 md:divide-x md:divide-y-0">
              {principles.map((principle) => (
                <article
                  key={principle.index}
                  className="py-8 md:px-8 md:first:pl-0 md:last:pr-0"
                >
                  <p className="font-mono text-[0.65rem] uppercase tracking-[0.22em] text-accent">
                    {principle.index}
                  </p>
                  <h3 className="mt-5 font-display text-2xl font-medium leading-tight tracking-[-0.02em] text-paper">
                    {principle.title}
                  </h3>
                  <p className="mt-3 text-sm leading-6 text-muted">{principle.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section
          id="how"
          className="scroll-mt-24 border-y border-line bg-surface/50 py-24 sm:py-28"
        >
          <div className="mx-auto max-w-7xl px-5 sm:px-8 lg:px-12">
            <div className="flex flex-col justify-between gap-6 lg:flex-row lg:items-end">
              <div>
                <Eyebrow>02 / How it works</Eyebrow>
                <h2 className="mt-5 max-w-2xl font-display text-4xl font-medium leading-[1.02] tracking-[-0.035em] text-paper sm:text-5xl">
                  From open licence to open player.
                </h2>
              </div>
              <p className="max-w-sm text-sm leading-6 text-muted">
                Curation is deliberate. Nothing reaches the public catalogue until its licence,
                audio, and metadata have passed review.
              </p>
            </div>

            <ol className="mt-14 grid gap-x-8 gap-y-10 sm:grid-cols-2 lg:grid-cols-4">
              {steps.map((step) => (
                <li key={step.index} className="border-t border-line pt-5">
                  <p className="font-mono text-[0.65rem] uppercase tracking-[0.22em] text-accent">
                    {step.index}
                  </p>
                  <h3 className="mt-5 font-display text-2xl font-medium text-paper">
                    {step.title}
                  </h3>
                  <p className="mt-3 text-sm leading-6 text-muted">{step.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section id="roadmap" className="scroll-mt-24 py-24 sm:py-32">
          <div className="mx-auto max-w-7xl px-5 sm:px-8 lg:px-12">
            <div className="grid gap-10 lg:grid-cols-[0.8fr_1.2fr] lg:gap-16">
              <div>
                <Eyebrow>03 / Roadmap</Eyebrow>
                <h2 className="mt-5 max-w-md font-display text-4xl font-medium leading-[1.02] tracking-[-0.035em] text-paper sm:text-5xl">
                  Built in public, one phase at a time.
                </h2>
                <p className="mt-6 max-w-sm text-base leading-7 text-muted">
                  No mock catalogue and no shortcuts. Each phase ships a working slice of the
                  platform, covered by tests and documented as it lands.
                </p>
              </div>

              <ol className="divide-y divide-line border-y border-line">
                {roadmap.map((item) => (
                  <li
                    key={item.phase}
                    className="grid grid-cols-[2.5rem_1fr] gap-x-4 gap-y-3 py-6 sm:grid-cols-[3.5rem_1fr_6rem] sm:items-start sm:gap-x-6"
                  >
                    <span className="font-mono text-xs tracking-[0.18em] text-muted">
                      {item.phase}
                    </span>
                    <div>
                      <h3 className="font-display text-2xl font-medium leading-tight tracking-[-0.02em] text-paper">
                        {item.title}
                      </h3>
                      <p className="mt-2 max-w-xl text-sm leading-6 text-muted">{item.body}</p>
                    </div>
                    <span
                      className={cn(
                        "col-start-2 w-fit rounded-full border px-3 py-1 font-mono text-[0.6rem] uppercase tracking-[0.18em] sm:col-start-3 sm:justify-self-end",
                        stateClasses[item.state],
                      )}
                    >
                      {stateLabels[item.state]}
                    </span>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-7xl flex-col gap-6 px-5 py-10 sm:px-8 lg:px-12 xl:flex-row xl:items-center xl:justify-between">
          <BrandMark compact />
          <p className="max-w-md text-sm leading-6 text-muted">
            An open-source home for openly licensed music. Source, architecture notes, and setup
            guides live in the repository.
          </p>
          <div className="flex shrink-0 items-center gap-4 whitespace-nowrap font-mono text-[0.62rem] uppercase tracking-[0.18em] text-muted">
            <span>MIT licensed</span>
            <span aria-hidden="true">·</span>
            <a href="#top" className="transition-colors hover:text-paper">
              Back to top ↑
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}

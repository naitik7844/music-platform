# ADR 0001 — Monorepo and client strategy

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** 1

## Context

Music Platform needs three clients — web, desktop, and mobile — over one API. Building three
separate codebases from day one would triple the maintenance of design, request handling, error
handling, and queue behaviour. The team is small and values fast local setup and one command that
checks everything.

## Decision

- Use a **single monorepo** at the repository root: pnpm workspaces for JavaScript/TypeScript and
  `uv` for the Python backend.
- **Web and desktop share React DOM UI** through `@music-platform/ui` and
  `@music-platform/features`. Both are Next.js 16 App Router hosts:
  - `apps/web` is a normal Next.js app.
  - `apps/desktop/ui` is statically exported (`output: "export"`) and loaded by a Tauri 2 shell in
    `apps/desktop/src-tauri`.
- **Mobile has its own UI** in `apps/mobile` using Expo and React Native. It shares
  `@music-platform/design-tokens`, `@music-platform/api-client`, and `@music-platform/playback-core`,
  but not DOM components.
- Platform-independent logic lives in plain TypeScript packages with no framework or platform
  imports.
- pnpm is pinned through `packageManager` (`pnpm@12.31.0`); TypeScript for shared tooling is pinned
  to `~5.9.3` because ESLint’s Next.js and typescript-eslint stacks require `< 6.0`. The mobile
  app keeps Expo’s template version (`~6.0.3`) because it is not part of the root ESLint/TypeScript
  toolchain.
- ESLint stays on the 9.x line for plugin compatibility. Each app has its own flat config; shared
  packages use the root config.

## Consequences

- One lockfile and one `pnpm check` cover the whole JavaScript side.
- Shared UI changes reach web and desktop together; the cost is that desktop UI cannot use Next.js
  server features.
- Design changes must be applied twice — once to the DOM primitives and once to React Native
  styles — with tokens keeping colours and type consistent.
- Workspace packages export TypeScript source and are listed in `transpilePackages` for Next.
- pnpm’s strict dependency resolution means packages must declare what they import (for example,
  `@music-platform/ui` declares its font packages and peers on React).
- The root TypeScript pin can lag the newest release while ESLint plugins catch up; mobile is
  isolated from that pin.

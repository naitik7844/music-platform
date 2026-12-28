# Contributing to Music Platform

Thank you for helping build a streaming service for openly licensed music. This guide explains how
to set up, what we expect from changes, and where the rules live.

## Before you start

- Read the [Code of Conduct](CODE_OF_CONDUCT.md). It applies to every project space.
- Read the [licensing policy](docs/licensing-policy.md). Catalogue changes that do not satisfy it
  will not be merged, however good the music is.
- For anything larger than a bug fix, open an issue first (or a draft pull request) so the approach
  can be agreed before you invest time.
- Found a security problem? Do **not** open a public issue. Follow [SECURITY.md](SECURITY.md).

## Ways to contribute

- Fix bugs or improve tests in the API, shared packages, or clients.
- Improve documentation, accessibility, or developer experience.
- Propose an approved open-music source (with its terms) or help review licence handling.
- Review pull requests, especially licence evidence and security-sensitive changes.
- Build roadmap items from [docs/roadmap.md](docs/roadmap.md) — check the issue tracker first to
  avoid duplicate work.

## Development setup

The full setup is in [docs/development.md](docs/development.md). In short:

```bash
pnpm install
uv sync --directory backend
pnpm check
```

`pnpm check` must pass before you request review. It runs ESLint, TypeScript, Vitest, Ruff, mypy,
pytest, and the web and desktop UI production builds. If your change touches the Tauri shell, also
run `cargo check` inside `apps/desktop/src-tauri` after `pnpm build:desktop:ui`, or note clearly in
the pull request that you could not.

## Ground rules for changes

1. **No fake features or data.** Do not add mock catalogue entries, placeholder artists, or UI that
   implies playback or downloads work before they do. Landing and empty states should describe
   real status.
2. **Licence metadata is not optional.** New track, release, or media endpoints must carry licence
   and attribution fields. Never add a path that imports or plays audio while bypassing the licence
   model from [ADR 0002](docs/adr/0002-open-catalogue-and-licence-gate.md).
3. **No scraping and no unreviewed sources.** Provider integrations need a terms review and an
   entry in `docs/sources.md`.
4. **Tests come with behaviour.** New logic needs unit tests; bug fixes need a test that fails
   before the fix. Backend tests must not require running infrastructure unless they are explicitly
   marked as integration tests.
5. **Types are strict.** TypeScript uses `strict` and `noUncheckedIndexedAccess`; Python is fully
   annotated and checked with mypy. Avoid `any`, `# type: ignore`, and `@ts-expect-error` unless
   there is a comment explaining why.
6. **Secrets never enter git.** Use `.env` locally; `.env.example` documents variable names and
   safe development defaults only.
7. **Keep pull requests focused.** One concern per pull request; separate refactors from behaviour
   changes; update lockfiles in their own commit when possible.

## Design and code conventions

- **Colours, fonts, spacing, and motion** come from `@music-platform/design-tokens` (CSS variables
  `--mp-*` for the DOM, TS exports for React Native). Do not hard-code new hex values in components.
- **New Tailwind classes** in workspace packages need a matching `@source` entry in
  `packages/ui/src/styles/globals.css`.
- **Shared UI** goes in `@music-platform/ui` (primitives) or `@music-platform/features` (screens);
  `apps/web` and `apps/desktop/ui` should stay thin route hosts.
- **Platform logic** (queues, formatting, playback state) belongs in framework-free packages so
  mobile can reuse it.
- **API errors** follow the `application/problem+json` contract with a stable `code`. Raise
  `AppError` for expected failures; let unexpected exceptions reach the generic handler.
- **Readability over cleverness.** Name things plainly, keep functions small, and explain _why_ in
  comments when the reason is not obvious from the code.
- **Accessibility:** semantic HTML, labelled controls, visible focus, keyboard operation for every
  interactive element, and respect for `prefers-reduced-motion`.

## Commits and pull requests

- Write commit messages in the imperative mood, optionally with a Conventional Commits prefix:
  `feat(api): add readiness checks`, `fix(ui): restore focus ring on primary buttons`,
  `docs: expand licensing policy examples`. Explain what changed and why; avoid “update stuff”.
- Branch from `main` and rebase or merge `main` as needed before merging.
- Fill in the pull request template: what changed, how it was verified, what was not verified, and
  any follow-ups. Attach screenshots for visual changes.
- Link related issues (`Closes #12`).
- At least one maintainer review is required. Do not merge your own pull request without review.
- CI must be green. If a job is flaky or unavailable, say so explicitly in the pull request.

## Adding or changing architecture decisions

Significant decisions — a new client framework, a data store, an auth mechanism, a licence policy
change, a media format — need an ADR in `docs/adr/`. Copy the structure of an existing record,
number it sequentially, and set status to `Proposed` in the pull request. Maintainers accept it by
merging with status `Accepted` (or reject it with a short note in the pull request).

## Adding a music source or licence

- **Source:** open an issue with the provider name, API documentation, terms of use, how licences
  are exposed per work, rate limits, and a real example of an openly licensed track. Do not write
  an adapter before the source is approved.
- **Licence:** propose the change to `docs/licensing-policy.md` with the licence name, identifier,
  URL, what it allows and forbids, and how attribution works. Allowlist code changes land together
  with the policy change.

## Reporting bugs and requesting features

Use the issue templates. For playback or API bugs, include steps to reproduce, expected versus
actual behaviour, your environment (OS, browser/device, Node/Python versions), and any
`X-Request-ID` from the failing response. Remove personal data and secrets from logs before
posting.

## Thank you

Every test, doc fix, accessibility improvement, and licence review makes the platform more
trustworthy. We are glad you are here.

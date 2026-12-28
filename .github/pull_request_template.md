## Summary

<!-- What does this pull request change, and why? Link related issues with "Closes #123". -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Refactor or chore (no intended behaviour change)
- [ ] Documentation
- [ ] CI, tooling, or dependency update
- [ ] Catalogue source or licensing policy change

## How this was verified

<!-- Paste the commands you ran and their results. Check everything that applies. -->

- [ ] `pnpm lint`
- [ ] `pnpm typecheck`
- [ ] `pnpm test`
- [ ] `pnpm lint:backend` and `pnpm typecheck:backend`
- [ ] `pnpm test:backend`
- [ ] `pnpm build` (web and desktop static export)
- [ ] `cargo check` in `apps/desktop/src-tauri` (after `pnpm build:desktop:ui`)
- [ ] Manual check in a browser or device — describe what you did below
- [ ] Not applicable — explain why

Manual verification notes:

## What was not verified

<!-- Be explicit: missing Docker or Rust locally, no real-device test, skipped CI job, etc. -->

## Screenshots or recordings

<!-- For visual changes. Before and after if helpful. Remove personal data. -->

## Checklist

- [ ] My commits use clear, imperative messages (for example `feat(api): add readiness checks`).
- [ ] I added or updated tests for new behaviour and bug fixes.
- [ ] I updated documentation or an ADR where behaviour, setup, or architecture changed.
- [ ] No secrets, tokens, or real credentials are included.
- [ ] No mock catalogue data or claims about untested features were added.
- [ ] Licence and attribution metadata are carried through any new track or media surface (or not applicable).
- [ ] New colours, fonts, or motion values come from `@music-platform/design-tokens` (or not applicable).
- [ ] Accessibility was considered: keyboard operation, focus, labels, reduced motion (or not applicable).

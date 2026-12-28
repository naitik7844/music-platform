# ADR 0003 — Opaque server-side sessions and per-client storage

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** 3 (implementation)

## Context

Accounts arrive in Phase 3 and must work across a browser, a Tauri desktop app, and a React Native
app. Each client has different storage guarantees. Browser storage is reachable by any script
running on the page, so long-lived bearer tokens in `localStorage` are a poor default. Tauri and
Expo ship OS-backed secure storage. Sessions also need immediate revocation (sign out everywhere,
moderation bans) and CSRF protection for cookie-based flows.

## Decision

- Use **opaque, high-entropy session tokens** stored **hashed** (for example SHA-256) in
  PostgreSQL, with expiry, last-used time, and device metadata. No JWT access tokens in clients.
- **Web:** the session token lives in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie scoped to the
  API. State-changing requests require a CSRF token (double-submit or synchroniser token) sent in
  a header. CORS remains an explicit allowlist with credentials.
- **Desktop:** the client authenticates without the browser cookie flow and stores its session
  token in **Tauri Stronghold**; the Rust side injects it into requests or exposes narrowly scoped
  commands, so the webview never keeps a durable token in web storage.
- **Mobile:** the session token is stored with **`expo-secure-store`** (Keychain / Keystore).
- Registration includes email verification and password reset; local development uses Mailpit
  over SMTP. Passwords are hashed with Argon2id.
- Sessions are revocable server-side; sign-out deletes the session row. Sensitive actions
  (password change, email change, session revocation) require re-authentication.

## Consequences

- Every authenticated request performs a fast indexed lookup by token hash; this is acceptable at
  MVP scale and can be cached in Redis later without changing the contract.
- Two auth transports (cookie + CSRF for web, bearer token for native clients) must both be
  covered by tests and documented in OpenAPI.
- Desktop and mobile need explicit sign-in UI that does not rely on cookies and handles token
  expiry gracefully.
- No token can be validated offline by design; revocation is immediate.
- Phase 1 only prepares the client shells and CORS origins for this model; no auth code exists
  yet.

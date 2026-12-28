# Security policy

Music Platform handles accounts, sessions, and media delivery, so we take security reports
seriously and appreciate responsible disclosure.

## Reporting a vulnerability

**Do not open a public issue, discussion, or pull request for a security problem.**

Use GitHub’s private vulnerability reporting on this repository: open the **Security** tab and
choose **Report a vulnerability**. That creates a private advisory visible only to maintainers. If
private reporting is not enabled yet on the repository, contact a maintainer directly through
GitHub to ask for a private channel before sharing details.

Please include:

- a description of the issue and the component or file affected;
- steps to reproduce, or a proof of concept, with the smallest setup that demonstrates it;
- the impact you believe it has (for example account takeover, media access without a session,
  licence bypass, or data exposure);
- any suggested fix or mitigation;
- how you would like to be credited.

Remove real credentials, tokens, and other people’s personal data from anything you send.

## What to expect

This is a volunteer open-source project; response times are best effort. We aim to:

1. acknowledge your report within a few days;
2. confirm the issue and its severity, and agree a disclosure timeline with you;
3. prepare and test a fix;
4. publish a GitHub security advisory and credit you (unless you prefer otherwise) once a fix is
   available or the agreed timeline has passed.

Please give us a reasonable opportunity to fix the issue before public disclosure.

## In scope

- The backend API in `backend/` (authentication and session handling, authorization, input
  validation, rate limiting, SSRF, injection, CORS, error handling).
- The shared JavaScript packages in `packages/`.
- The web, desktop, and mobile clients in `apps/`, including the Tauri configuration and CSP.
- Infrastructure configuration in `docker-compose.yml` and CI workflows, where the default
  configuration could expose users or contributors (for example leaked secrets or unsafe
  defaults presented as production-ready).

## Out of scope

- **Music rights and licensing complaints.** These are not security vulnerabilities. Use the
  takedown process in [docs/licensing-policy.md](docs/licensing-policy.md) or contact maintainers
  privately; the same private channel is fine for rights claims.
- Findings that require a compromised device, a rooted/jailbroken OS, or a malicious browser
  extension with broad permissions.
- Denial-of-service through bulk traffic without a specific bypass or amplification vector.
- Missing hardening headers or best-practice suggestions with no demonstrated impact. You can open
  a normal issue for those.
- Vulnerabilities in third-party dependencies that are already publicly disclosed and have no
  exploitable path in this project’s usage; report them upstream and, if useful, open an issue
  here to track the upgrade.
- Reports produced solely by automated scanners without a demonstrated, reproducible issue.

## Safe harbour

We will not pursue legal action against researchers who:

- act in good faith and avoid privacy violations, data destruction, and interruption of service;
- test only against their own local deployment or a test instance they are authorised to use;
- do not access, modify, or exfiltrate other users’ data;
- give us reasonable time to remediate before public disclosure.

## Supported versions

The project is pre-1.0. Security fixes land on the `main` branch and in the latest tagged
pre-release; older pre-release tags are not maintained. The supported-version table will be
revisited at the first stable release.

## Handling secrets

Never commit real credentials, tokens, or private keys. If you accidentally push a secret, revoke
or rotate it immediately and contact maintainers so the commit history can be cleaned up; deleting
the file in a later commit is not enough.

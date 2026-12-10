# Development guidance

This is a unified Hermes plugin: Python tools/provider, a Desktop SDK panel, settings and tests. Extend through Hermes plugin APIs; do not patch installed Hermes files or replace built-in functions.

## Baseline and scope

- Read relevant source, manifest and tests first. Inspect the branch and working changes; preserve unrelated edits.
- Distinguish the checkout, installed agent package and Desktop copy. Local tests do not prove which revision the running app uses.
- Preserve existing configuration, other disabled toolsets, manual work and request history during migration.
- Keep documentation aligned with the final behavior. Label unverified hosts, service capabilities and billing outcomes accurately.

## Protected behavior

- Always send `enable_safety_checker: true`; no bypass option or model fallback.
- Consent covers the current conversation and exact generation/billing profile. Model, quality, dimensions, quantity, format or tariff changes require new consent. Preserve revocation while a card is open.
- Saved consent does not authorize cron, unattended turns, autonomous batches, hidden variants or automatic POST retries.
- Persist an attempt before paid submission. Redelivery of the same call reuses its receipt. A lost submit response is unknown, not proof that it was free or safe to repeat.
- Keep direct tools separate from built-in dispatch so a discovery failure cannot select legacy FAL.
- Scope RPC and preferences to the authoritative session and connection. A late response must not update another chat after switching.

## Secrets and service boundaries

- Use Hermes secret storage for `FAL_KEY`. Never commit credentials, profile data, request databases, signed headers or real tokens in fixtures.
- Never expose keys through chat output, panel snapshots, diagnostics, command arguments or logs. Return only whether a key is configured.
- Keep keyed requests on documented fixed FAL origins; reject redirects and untrusted receipt URLs. Keep TLS verification enabled.
- Verify model contracts and billing units before expanding the catalog. Catalog presence is not proof of quota, billing access or successful generation.
- Estimates and local thresholds are not server billing caps. Do not silently broaden key permissions or substitute another account/provider.

## Implement and verify

- Python owns generation settings and validation. Reflect supported capabilities in the panel without inventing tool arguments.
- Use disposable state and mocked HTTP/consent in unit tests and CI; no real inference there.
- Check consent reuse/re-prompting, refusal/cancellation, tariff changes, concurrent/repeated delivery, partial failure and restart recovery.
- For panel changes, check chat/connection switching, late responses, busy states, validation and narrow layouts. Inspect real Desktop controls when available.
- Run from the repository root:

  ```bash
  python -B -m unittest discover -s tests
  node --test tests/desktop-ui.test.cjs
  hermes plugins validate . --json
  hermes plugins doctor .
  ```

- The GitHub Actions workflow runs Python 3.14 and Node.js 22 tests on Ubuntu and Windows, with read-only repository permissions and no service credentials. Keep this workflow free of paid inference and privileged pull-request execution. A passing unit job does not substitute for checking the installed Hermes Desktop UI.

- Inspect package entry points, manifest, assets and final diff. Exclude caches and local state. Do not weaken assertions to make checks pass.
- Report checks and limitations accurately. Installation, publication and live activation are separate outcomes.

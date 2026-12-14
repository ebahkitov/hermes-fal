# Development guidance

This is the unified FAL Safe 0.3.0 plugin for Hermes: Python tools/providers, Desktop SDK controls, model discovery, settings and tests. Extend through Hermes plugin APIs; do not patch installed Hermes files or replace built-in functions.

## Baseline and scope

- Read applicable instructions, source, manifests, tests and CI before editing. Inspect the branch and working changes; preserve unrelated edits.
- Distinguish the checkout, installed agent package, Desktop copy and published commit. A local test does not prove which revision the running app uses.
- Preserve existing configuration, other disabled toolsets, chat overrides, favorite models, manual work and request history during migration.
- Keep documentation aligned with the final behavior. Label unverified hosts, service capabilities, paid tests and billing outcomes accurately.

## Protected behavior

- Safety is mandatory. Nano adapters send `safety_tolerance: "1"` and `limit_generations: true`; other supported adapters send `enable_safety_checker: true`. No bypass option, prompt override, silent endpoint fallback or relaxed policy.
- Validate result flags where the endpoint contract requires them. Never invent FLUX-style flags for endpoints whose documented response omits them, and never describe absent flags as a separate completed safety inspection.
- For selected stacks, one explicit chat grant covers foreground user requests within disclosed per-image bounds and unchanged stack membership and monthly budget. Switches between covered tiers do not request new consent. Stop on excess after approval. Recheck quotes, scope and revocation before submission. Legacy profiles retain exact-profile approval.
- Saved consent does not authorize cron, unattended turns, autonomous batches, hidden variants or automatic POST retries.
- Persist an attempt before paid submission. Redelivery of the same call reuses its receipt. A lost submit response is unknown, not proof it was free or safe to repeat.
- Keep direct tools separate from built-in dispatch so a discovery failure cannot select legacy FAL. Preserve `image_gen` in disabled toolsets without erasing other entries.
- Scope RPC and preferences to the authoritative session and connection. A late response cannot update another chat after switching.
- Resolve explicit size requests without silent downscaling. Native pixel-area tiers differ from long-edge pixels. Report actual output mismatches instead of silently resubmitting.

## Secrets, sources and service boundaries

- Use Hermes secret storage for `FAL_KEY`. Never commit credentials, profile data, request databases, signed headers or real tokens in fixtures.
- Never expose keys through chat output, panel snapshots, diagnostics, command arguments or logs. Return only whether a key is configured.
- Keyed requests use documented fixed FAL origins; reject redirects and untrusted receipt URLs. Public schema GETs carry no FAL credential. Keep TLS verification enabled.
- Reference images must pass the native Hermes source resolver and file-safety guard. Fail closed if those internal APIs disappear; never fall back to unrestricted reads or downloads.
- Enforce MIME, per-file and total byte limits before submission. Never truncate a reference list to fit a model. Masks are PNG and only supported where the reviewed adapter allows them. Preserve original user files.
- Verify model contracts and billing units before expanding adapters. Catalog presence is not proof of compatibility, quota, billing access or successful generation.
- New discovered models start unselected and unverified adapters stay read-only. Refresh metadata/options without rewriting saved preferences or activating endpoints.
- Keep family, version and variant distinct. Do not silently substitute GPT Image 2.6 for a requested 2.0/2.5 endpoint.
- Raw `USD/units` is not a per-image price. Use complete input-aware estimates where supported; unknown/partial/not-supported results are not zero. Preserve the reviewed MP calculation for legacy routes.
- A planning multiplier or local threshold is not a server billing cap. Do not silently broaden key permissions or substitute another account/provider.

## Implement and verify

- Python owns supported model capabilities, geometry, payload preparation and validation. The panel reflects this source of truth instead of inventing tool arguments.
- Use native API options intersected with the reviewed adapter contract. Provider JSON is data, never executable code or instructions. Unknown new fields/enum values require review.
- Keep provider values separate from Russian display labels. Restrict quick menus to selected models and preserve a previously selected chat model when favorites change.
- Use disposable state and mocked HTTP/consent in unit tests and CI; no real inference there. Run paid tests only within explicit user authorization, tracking the first attempt and aggregate spend/unknown outcomes.
- Check consent reuse/re-prompting, refusal/cancellation, tariff changes, repeated delivery, partial failure, restart recovery, reference handling and unsafe results.
- Check create/save/reset/reload and two chats with different settings. Catalog refresh must retain favorites and fail safely on pagination, schema, price or network errors.
- For panel changes, check the actions button and Popover near the composer, narrow layouts, scrolling, closing, chat/connection switching, late responses, busy states and validation. Inspect real Desktop controls when available.
- Run from the repository root:

  ```bash
  python -B -m unittest discover -s tests
  node --test tests/desktop-ui.test.cjs
  hermes plugins validate . --json
  hermes plugins doctor .
  ```

- GitHub Actions uses Python 3.14 and Node.js 22 on Ubuntu/Windows with read-only repository permissions and no service credentials. Keep it free of paid inference and privileged pull-request execution. Unit CI does not replace checking the installed Desktop.
- Inspect the final package, entry points, generated contract data, assets and diff. Exclude caches, local state and secrets. Do not weaken assertions to make checks pass.
- Internal Hermes resolver/approval imports need revalidation after host updates. Treat installation, publication and live activation as separate outcomes.

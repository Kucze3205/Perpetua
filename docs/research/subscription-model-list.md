# Does `/v1/models` with a subscription token list the models the subscription can use?

Research for [#439](https://github.com/Kucze3205/Perpetua/issues/439), under map
[#405](https://github.com/Kucze3205/Perpetua/issues/405). Question: `GET https://api.anthropic.com/v1/models` called
as in `engine/.github/loop/common.py` `probe()` (`Authorization: Bearer $CLAUDE_CODE_OAUTH_TOKEN`,
`anthropic-beta: oauth-2025-04-20`) - does it return exactly the models the subscription plan covers, or the whole
API catalog? Does it use 5h/7d quota? If it does not reflect the plan, what cheap way tells the engine whether a model
is usable before it starts a session?

Sources are Anthropic first-party docs only, all in English (no non-English primary source exists for this API).
Fetched 2026-12-05. **Nothing was tested live**: no token was used for this research, so every statement about actual
behavior with a subscription token is marked unknown below.

## Answer in short

1. **Unknown from primary sources, and the docs point away from "exactly the plan's models".** The `/v1/models` page
   documents only API-key auth and describes the response as "the models ... available for use in the API". It says
   nothing about OAuth/subscription tokens, plans, or quota. The per-model facts it returns (`lifecycle`,
   `capabilities`) are about the model, not about an account's plan.
2. **Claude Code itself does not use `/v1/models` to learn what a subscription can use.** Its model discovery through
   `/v1/models` exists only for gateways and "doesn't run" when `ANTHROPIC_BASE_URL` is unset or points at
   `api.anthropic.com`. Plan availability is decided by Claude Code from account type and entitlements, not from this
   endpoint.
3. **Quota use of `/v1/models`: not documented.** It is a metadata read, not inference, so no token usage is
   plausible, but no source states it. The `probe()` docstring ("Costs no subscription quota") is an assumption until
   measured.
4. **Cheapest reliable way to know a model is usable: ask the model.** The only documented signal is that a request
   for an unusable model fails (Claude Code: first request gives "There's an issue with the selected model", and it
   "doesn't reject a mistyped value up front"). `probe_limit()` in `common.py` already is that shape: one
   `/v1/messages` call, `max_tokens: 1`. It costs a sliver of quota but is the only check that is true by
   construction. A static plan-to-model table from the Claude Code docs is the quota-free alternative, but it goes
   stale.

## Evidence

### What `/v1/models` documents

Source: [List Models](https://platform.claude.com/docs/en/api/models-list) (the old `docs.anthropic.com` URL
301-redirects there).

- "List available models. The Models API response can be used to determine which models are available for use in the
  API."
- The only auth in the example is `Authorization: Bearer $ANTHROPIC_API_KEY`. No OAuth, no
  `anthropic-beta: oauth-2025-04-20`, no mention of subscriptions.
- Fields per model: `id`, `display_name`, `created_at`, `lifecycle` (`active` / `deprecated` / `retired`),
  `deprecated_at`, `retires_at`, `line` (`haiku` / `sonnet` / `opus` / `fable` / `mythos`), `max_input_tokens`,
  `max_tokens`, `capabilities`. Nothing plan-, seat- or credit-related.
- `lifecycle: deprecated` means "remains callable for organizations with existing access", i.e. even the API catalog is
  not simply "all models for all callers"; visibility can depend on the caller's organization. How that applies to a
  subscription token is not stated.
- Optional `anthropic-workspace-id` header: "Only needed for credentials that can act on more than one Workspace."
  Shows the endpoint is credential-scoped in at least some respects; says nothing about plans.
- Rate limits / quota for this endpoint: not mentioned on the page.

The `oauth-2025-04-20` beta header and subscription use of the Messages API appear in Claude Code's own client and in
third-party reverse-engineering, not in the API reference. Third-party code (e.g. a Rust client that calls
`/v1/models?limit=1000` with OAuth headers) shows people send such a request, but not what it returns; not a primary
source and not used for conclusions.

### What Claude Code does about plan availability

Source: [Model configuration](https://code.claude.com/docs/en/model-config) (first 100k of 142k characters read, plus
the 1M-context section from offset 100000), and
[LLM gateway protocol: Model discovery](https://code.claude.com/docs/en/llm-gateway-protocol#model-discovery).

- Availability depends on "account type and provider, organization restrictions delivered at sign-in, the managed
  `availableModels` allowlist, and checks made when you switch models" (summary of the page; no API call that lists a
  plan's models is described).
- Plan facts are in prose: default model by account type ("Pro, Max, Ultra, Team, Enterprise, and Anthropic API:
  defaults to Opus 5.5"); "No Fable model is the account-type default on any plan"; Fable "can bill to usage credits
  instead of drawing on your plan's included limits" and then the picker shows "Requires usage credits"; Opus 4.6 1M
  is included on Max/Ultra/Team/Enterprise, Sonnet 4.6 1M "requires usage credits on every subscription plan", Pro
  needs credits for both.
- Enterprise restrictions "[are] delivered with the account's entitlements when Claude Code authenticates, separate
  from any `availableModels` list in settings, and the server enforces the same restriction independently when a
  session is created." So entitlements travel with authentication, not via `/v1/models`. "Haiku models are always
  available and can't be disabled."
- "Claude Code checks these plan requirements only when it connects to the Anthropic API directly."
- Gateway model discovery: "Claude Code can query the gateway's `/v1/models` endpoint at startup ... Discovery is off
  by default so that gateways backed by a shared API key don't surface every model the key can access to every user."
  It "doesn't run when ... `ANTHROPIC_BASE_URL` is unset or points at `api.anthropic.com`." This is the strongest
  indirect signal: when Claude Code talks to Anthropic directly it does not rely on `/v1/models` for its picker.
- Failure signal for an unusable model: "Claude Code doesn't reject a mistyped value up front. The session starts, and
  the first request produces 'There's an issue with the selected model.'" `--fallback-model` triggers on
  "overloaded, unavailable, or ... non-retryable server error", never on "authentication, billing, rate-limit"
  errors.

## What this means for the engine

- Do not treat "model id present in `/v1/models`" as proof "usable on this subscription". At best it is a catalog
  check (model exists, not retired); whether it also filters by plan is unverified.
- `probe()` as a liveness check (200 alive / 401 dead / 403 revoked) is a separate matter and was not examined here.
- Options for a "is model X usable" check before a session, from cheapest to most truthful:
  1. Static table of plan -> models taken from the Claude Code docs (no quota, can go stale, plan type of the
     token's owner must be known; the token does not reveal it by any documented endpoint).
  2. `/v1/models` as catalog sanity (not retired, `lifecycle`) - quota use undocumented.
  3. One-token `/v1/messages` call on the exact model, as `probe_limit()` already does for Haiku. Truthful, not free:
     uses a sliver of the 5h/7d window. The failing status code/body for a plan-excluded model is not documented in
     the sources read.

## Unknown (would need a live test)

- What `/v1/models` returns with a subscription OAuth token: full catalog, plan-filtered list, or an error.
  Cheapest test: call it once with each plan's token (Pro, Max) and diff the result against the API-key result.
- Whether that call moves the 5h/7d counters. Cheapest test: read the `anthropic-ratelimit-unified-*` headers
  (already parsed in `probe_limit()`) on a `/v1/messages` call before and after several `/v1/models` calls.
- The exact HTTP status and body when a subscription token requests a model its plan excludes (e.g. a Fable model on a
  plan that bills it to usage credits).
- The model-config page was read only through a summarizing fetch; its last ~42k characters in the first pass were
  re-read from offset 100000 and covered only the 1M-context and env-var sections. Sections not seen could mention
  other detection mechanisms.
- A reported third-party issue claims `claude setup-token` tokens (`sk-ant-oat01-*`) were rejected by the API from
  about 2026-02-20 ([claude-code#28089](https://github.com/anthropics/claude-code/issues/28089)); not verified here and
  unrelated to the question except as a reminder that OAuth-token behavior on the public API is not a documented
  contract.

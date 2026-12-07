# Session reports and suggestions

Before the agent starts, the engine exports trusted marked comment bodies into
`.session/reports/` for Policymaker and shaper sessions. `index.json` lists issue IDs,
local paths, comment URLs and body SHA-256 snapshots. Each issue JSON includes the
complete body. Reports cover the last five iterations in the input state, plus
sources of pending suggestions. The existing trusted-author check and report marker
are both required. Agents need neither `gh` nor credentials to read this input.
Explicit report selectors for other roles use the declarative exports contract.

Any session can produce `.session/suggestions.json`. The engine does not read it: when the session ends, the
epilogue archives the raw text (at most 256 KiB) as `iterations/suggestions/<issue>.json`, a protected path outside
`.github/`, once per session. A final report is also snapshotted below the protected
`.github/loop/data/session-reports/<issue>/` directory, and iteration session summaries refer to those paths.

Everything else about suggestions is policy. `policy/session-state.py` validates the archived outboxes (an array of at
most 100 objects with exactly `kind`, `what`, `why` and `evidence`; nonempty strings of at most 20,000 characters, `kind` a
lowercase identifier), gives each entry an ID derived from the source issue and its content, and lists the pending ones in
`loop-state.json` `suggestions` with their source report, plus `suggestion_diagnostics` for refused entries.
The Policymaker decides a suggestion by writing `policy/suggestion-decisions.json`,
`{"<id>": {"status": "handled" | "rejected", "reason": "..."}}`, as part of its policy change; the decision holds when that
change merges. `policy/policymaker-trigger.py` receives the outboxes no Policymaker session has been shown yet
(`new_outboxes`) and decides whether they call it.

## Token fields of the iteration record

Each session in `outcome.sessions` carries `tokens` (`in`, `out`, `cache_read`, `cache_write`), `turns`,
`cache_read_per_turn` (the cache read divided by the turns, a whole number; null without turns) and `limit_snapshots`: one
entry per pass of the session, in order. A pass's entry holds `ended_at` and, when the provider measured its limits,
`measured: true` with `five_hour` and `seven_day` (`used_pct`, `resets_at`, each null when that window was not reported);
otherwise `measured: false`. Nothing is ever recorded as zero when it was not measured.

`outcome.tokens` sums the sessions: the totals, `by_model`, `cache_read_share` (cache read over fresh input plus cache read
plus cache write), `cache_read_per_turn` over all turns, and `limit_snapshot`: the snapshot of the pass that ended last in
the iteration, or `{"measured": false}` when that pass measured nothing (it then hides earlier readings). The limit
snapshots are read-only facts; usage is not computed as the difference between two snapshots, because resumes after a
limit and parallel sessions break that difference.

# AGENTS.md — engineering orientation

Guide for a developer or AI agent working *in* this repo. For setup/usage see
[`README.md`](README.md); for design rationale see [`PLAN.md`](PLAN.md).

## What this is

A local, single-user Gmail triage agent. A scheduled Python worker polls Gmail for new
mail, asks the Claude API to classify each message into one of four categories
(`AI/Junk`, `AI/Info`, `AI/Action`, `AI/Review`), and applies that `AI/*` Gmail label. It is
**label-only**: it never sends, deletes, archives, or trashes anything.

## Hard invariants (do not break these without an explicit decision)

1. **Label-only.** The only mutation to Gmail is `messages.modify` adding label IDs
   (`gmail_client.apply_labels`). No send, no delete, no archive. OAuth scope is
   `gmail.modify` and nothing wider. A digest is a *local file*, never an email.
2. **Idempotent.** Every message is classified at most once (`decisions.msg_id` PK +
   `state.has_seen`). Re-running a cycle processes zero already-seen mail.
3. **Reversible & safe to preview.** `--dry-run` must never write to Gmail *or* the DB.
4. **`--digest` is DB-only.** It must run without Gmail/API credentials or the Google SDK
   installed. This is why `gmail_client` is imported lazily inside functions, not at module
   top — keep it that way.

## Code map

| File | Responsibility | Key functions |
|---|---|---|
| `classify.py` | Entry point + orchestration. Owns argument modes and the per-cycle loop. | `main`, `run_cycle`, `select_ids`, `harvest_corrections`, `build_digest`, `load_examples` |
| `classifier.py` | Pure-ish Claude layer: prompt, tool schema, and deterministic label derivation. No I/O except the API call. | `classify`, `map_to_labels`, `primary_category` |
| `gmail_client.py` | All Gmail API contact: auth, incremental sync, fetch, label CRUD. | `get_service`, `list_new_ids`, `get_message`, `ensure_labels`, `apply_labels`, `message_label_ids` |
| `state.py` | SQLite persistence. No business logic. | `connect`, `get/set_cursor`, `has_seen`, `record_decision`, `recent_decisions`, `record/recent_corrections` |
| `config.toml` | Models, label names, thresholds, tuning knobs. Read via `tomllib`/`tomli`. | — |
| `rules.md` | The user's plain-English triage rules. Injected into the (cached) system prompt. The #1 quality lever. | — |
| `scripts/*.ps1` | Windows Task Scheduler registration + logged run wrappers. | — |
| `tests/` | `test_mapping.py` (offline, no deps) and `eval.py` (golden-set accuracy, needs API key). | — |

## Data flow (one normal cycle)

```
main()                              # classify.py — picks mode from argv
  └─ run_cycle()
       ├─ load_examples()           # recent corrections -> few-shot tuples (state.py)
       ├─ select_ids()              # historyId cursor -> new message IDs (gmail_client)
       │     └─ on expired cursor (404): fall back to recent backfill + reset cursor
       ├─ ensure_labels()           # create AI/* labels if missing (gmail_client)
       └─ for each new id:
            ├─ get_message()        # fetch + parse to flat dict (gmail_client)
            ├─ classify()           # Claude tool-use -> {category, urgent, important, confidence, ...} (classifier)
            ├─ map_to_labels()      # deterministic dict logic -> ["AI/..."] (classifier)
            ├─ apply_labels()       # messages.modify add labels (gmail_client)
            └─ record_decision()    # persist (state.py)
       └─ set_cursor()              # advance historyId after a clean pass
```

## The classification model

One `category` plus two metadata booleans, returned via a forced `classify_email` tool call
(so output is schema-validated, never parsed from prose):

- `category`: `junk | info | action | review` — the label, chosen directly by the model.
- `urgent`, `important`: booleans describing the email; metadata only (feed the digest, never
  become their own labels). Delegation is out of scope — "please route this" is `action`.

The label is **derived in code** (`map_to_labels`), so low confidence can override the model:

| Condition | Label |
|---|---|
| `confidence < threshold` (0.6) or `category=review` | `AI/Review` |
| `category=junk` | `AI/Junk` |
| `category=info` | `AI/Info` |
| `category=action` | `AI/Action` |

`primary_category()` reverses a label-name set back to one category key
(`action > info > junk`; `review` is a tray, not a category). It is the shared basis for both
digest grouping and correction detection.

## SQLite schema (`state.db`, gitignored, no migrations — delete to reset)

- `sync_state(id=1, last_history_id)` — single-row incremental-sync cursor.
- `decisions(msg_id PK, thread_id, classified_at, subject, sender, category, urgent, important,
  confidence, reason, applied_label, model)` — one row per classified message.
- `corrections(msg_id PK, predicted_label, actual_label, subject, sender, noticed_at)` —
  harvested when you re-file a message by hand.

## The personalization loop (no training)

1. Agent labels mail and records the decision.
2. You manually move a message to a different `AI/*` label in Gmail.
3. `--learn` (`harvest_corrections`) compares stored decision vs. the message's *current*
   labels; a changed category is written to `corrections`.
4. Next cycle, `load_examples` injects the most recent corrections as **few-shot** examples
   in the *user* turn (not the system prompt — that stays cached).

## Conventions

- **Style:** stdlib-first, small functions, module docstrings explain the "why". Match it.
- **Prompt caching:** the system prompt (instructions + `rules.md`) carries
  `cache_control`. Anything dynamic (few-shot corrections, the email) goes in the user turn
  so the cache key is stable. Don't move dynamic content into `system`.
- **Models:** pinned IDs in `config.toml` (`claude-haiku-4-5-20251001` primary). `fallback`
  (Sonnet 4.6) is reserved for future low-confidence escalation — not yet wired.
- **Python 3.10 support:** the box runs 3.10.9, so `tomllib` has a `tomli` fallback. Don't
  assume 3.11+ built-ins.
- **Secrets:** `credentials.json`, `token.json`, `.env`, `*.db` are gitignored. Never commit
  them or print token contents.

## How to extend (common tasks)

- **Change triage behavior:** edit `rules.md` — no code change. Re-run `python tests/eval.py`
  before/after to confirm you didn't regress the golden set.
- **Add a category/label:** add it to `config.toml [labels]`, extend the `category` enum +
  instructions in `classifier.py`, `map_to_labels`, and `_CATEGORY_KEYS` if it's a real
  category (vs. a tray like `review`).
- **Enable Sonnet escalation:** in `run_cycle`, re-call `classify` with
  `cfg["model"]["fallback"]` when `confidence < threshold`, before falling back to `Review`.
- **Real-time instead of polling:** replace the `select_ids` cursor poll with a Pub/Sub push
  endpoint (see `PLAN.md §12`); the rest of the pipeline is unchanged.

## Verification status

- ✅ Offline: all modules byte-compile (3.10.9); `tests/test_mapping.py` 8/8; digest +
  corrections logic verified against a temp DB.
- ⛔ Not yet run live (needs `credentials.json` + `ANTHROPIC_API_KEY` + filled `rules.md`).
  The Gmail-touching paths and the real Claude call are therefore unproven end-to-end.
  First live check: `python classify.py --dry-run`.

## Gotchas

- `users.watch`/history IDs expire (~7 days). `list_new_ids` returns `(None, None)` on a 404
  so `select_ids` can recover via backfill — preserve that contract if you refactor sync.
- `get_message` truncates the body to `body_char_limit` and may return raw HTML when there's
  no `text/plain` part; that's acceptable signal, but don't assume clean plaintext.
- Task Scheduler inherits env from the **user** profile — `ANTHROPIC_API_KEY` must be a user
  env var, not just set in a shell session, or scheduled runs will fail to auth.
```

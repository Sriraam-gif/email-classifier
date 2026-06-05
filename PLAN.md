# Email Classifier — Implementation Plan

> Personal Gmail triage agent. Local Python worker, polls every ~5 min, classifies new
> mail with the Claude API, applies Gmail labels. Label-only (reversible, never deletes
> or sends). Decisions locked 2026-05-30.

## 1. Locked decisions

| Decision | Choice | Why |
|---|---|---|
| Action level | **Label-only** | Reversible in one click; nothing deleted or sent. |
| Trigger | **Scheduled poll ~5 min** (Windows Task Scheduler) | No cloud infra, no public webhook; 5-min latency is fine for personal mail. |
| Hosting | **Local Windows machine** | Free, private, simplest. Runs when PC is on. |
| Privacy | **Claude API OK** | Subject+sender+body of new mail sent per-email; not used for training. |
| Gmail access | **Direct Gmail API** (not MCP) | Headless worker is simpler with the API than an MCP client. MCP optional later for interactive use. |
| Brain | **Claude Haiku 4.5**, escalate ambiguous to Sonnet 4.6 | Cheap, fast, structured output; prompt-cached system prompt. |

## 2. The classification model (the hard part)

### 2.1 One category, with urgency/importance as metadata

Every email gets exactly one category. The model picks it directly:

- **`junk`** — no useful value.
- **`info`** — useful to read, but no action needed.
- **`action`** — the reader needs to do something.
- **`review`** — uncertain, or risky (phishing / account-security / money / legal) — look first.

Two booleans, **`urgent`** and **`important`**, are captured alongside as internal metadata.
They describe the email (and feed the digest) but do not split into their own labels — keeping
the label set to four keeps triage simple. Delegation is intentionally out of scope: an email
asking *you* to route something is still an `action` for you.

### 2.2 Structured output schema (Claude tool-use — no parsing)

```jsonc
{
  "category": "junk|info|action|review",
  "urgent":    true,                  // internal metadata
  "important": true,
  "confidence": 0.0,                  // 0..1
  "reason": "one sentence"
}
```

### 2.3 Label mapping (deterministic, in code — not asked of the model)

| Condition | Gmail label |
|---|---|
| `confidence < 0.6` OR `category == review` | `AI/Review` |
| `category == junk` | `AI/Junk` |
| `category == info` | `AI/Info` |
| `category == action` | `AI/Action` |

Low confidence becomes its own visible tray — you are never silently handed a wrong bucket.

### 2.4 Signals the prompt tells the model to weigh

From the 2025–26 literature (rate urgency *and* extract who-must-act; many signals, very
specific instructions):

- **Sender identity & relationship** — boss / client / teammate / automated / stranger / list.
- **Explicit asks** — "can you", "please review", deadlines, "?", "by EOD".
- **Addressing** — are you in `To` (likely yours) vs `Cc`/`Bcc` (likely FYI)?
- **Automated markers** — `no-reply@`, `List-Unsubscribe` header, bulk/promo footers → Junk/Info lean.
- **Urgency language** — deadlines, "ASAP", outage/incident, "urgent". (Note: also a phishing
  signal — see §7.)
- **Your domain/role** — from `rules.md`: which topics/repos/systems are *yours* (so mail about
  them is `action`) vs. noise you can ignore.

## 3. `rules.md` — your triage rules in plain English (editable, no code change)

The single most important tuning surface. Plain prose injected into the prompt (and
prompt-cached). Draft starter:

```markdown
# Who I am
- Name: <you>. Role: <role>. I own: <systems/repos/topics that are mine>.

# Always Junk
- Promotions, newsletters I don't read, cold sales, "you may also like".
- Anything with List-Unsubscribe that isn't from <senders I actually read>.

# Always Action (mark important) regardless of wording
- Anything from <boss/spouse/key client emails>.
- Production incidents for <my systems>.

# Info, not action
- FYI threads where I'm only Cc'd and there's no ask directed at me.
- Receipts, confirmations, calendar invites I've already accepted.

# Review (uncertain or risky)
- Phishing, account/security alerts, money movement, legal — look before filing.
```

This file is how you correct the agent's *judgment* over time — edit prose, re-run the eval,
no code touched.

## 4. Personalization loop (no ML training)

1. Agent labels new mail.
2. You occasionally **re-label** by hand in Gmail (move `AI/Info` → `AI/Action`).
3. Next run detects mismatches (its stored decision vs. the label now on the thread) and
   records them in SQLite as **corrections**.
4. The N most recent corrections are injected as **few-shot examples** in the prompt
   ("here's how I actually triaged these"). Optionally, recurring patterns get promoted into
   `rules.md`.

This is online personalization with zero model training — just retrieval of your past corrections.

## 5. Data model (SQLite, local)

```sql
-- single-row cursor for incremental sync
CREATE TABLE sync_state (id INTEGER PRIMARY KEY CHECK (id=1), last_history_id TEXT);

-- one row per classified message
CREATE TABLE decisions (
  msg_id       TEXT PRIMARY KEY,
  thread_id    TEXT,
  classified_at TEXT,
  category     TEXT,
  urgent       INTEGER,
  important    INTEGER,
  confidence   REAL,
  reason       TEXT,
  applied_label TEXT,
  model        TEXT
);

-- corrections harvested when you re-label by hand
CREATE TABLE corrections (
  msg_id        TEXT PRIMARY KEY,
  predicted_label TEXT,
  actual_label  TEXT,         -- the AI/* label you moved it to
  subject       TEXT,
  sender        TEXT,
  snippet       TEXT,
  noticed_at    TEXT
);
```

## 6. Gmail API specifics

- **Auth:** OAuth 2.0 *installed-app* flow. Scope: `gmail.modify` (read + label; no send, no
  delete). One-time browser consent → cache `token.json`; auto-refresh after.
- **Incremental sync:** `users.history.list(startHistoryId=...)` returns only what changed
  since last run → fetch only new `messagesAdded`. Store the new `historyId`. First run (no
  cursor) backfills the last ~20 messages only.
- **Fetch:** `users.messages.get(format='metadata'|'full')`. Use `metadata` (headers +
  snippet) for the cheap first pass; pull `full` body only if needed.
- **Label:** ensure `AI/*` labels exist (`labels.list` → create missing once), then
  `messages.modify(addLabelIds=[...])`.
- **Quota:** trivial at personal scale (per-user limits are generous; we touch a handful of
  messages per cycle).

## 7. Safety & failure modes

| Risk | Mitigation |
|---|---|
| Misclassification | Label-only → one-click reversible. `AI/Review` tray for low confidence. |
| Phishing exploiting urgency | Urgency words alone never force `action`; risky mail goes to `AI/Review`. Weight sender auth + `rules.md`. Never auto-act on links. |
| Creds leak | `credentials.json`, `token.json`, `*.db` all gitignored. |
| Claude API down | Cycle logs error, leaves mail unlabeled, retries next poll. Idempotent — safe to re-run. |
| Double-processing | `decisions.msg_id` PK + historyId cursor → each message classified once. |
| Bad prompt change | Golden eval set (§8) gates every prompt/rules edit. |
| Cost surprise | `--dry-run`; daily token log; Haiku + caching keeps it ~cents/month. |

## 8. Evaluation methodology

- **Golden set:** you hand-label ~30–50 real recent emails once (`tests/golden.jsonl`:
  `{subject, sender, snippet, expected_label}`).
- **Harness:** `python -m tests.eval` runs the classifier over the golden set, prints a
  confusion matrix + per-category precision/recall.
- **Gate:** run before/after every prompt or `rules.md` change. A change that drops accuracy
  on the golden set doesn't ship.
- **Target:** Junk/Info ≥ 95% (cheap to get right), Action recall ≈ 100% (a missed action is
  the only truly costly error — bias the prompt toward over-flagging Action).

## 9. Project structure

```
email-classifier/
  classify.py        # entry: sync → classify → label (+ --dry-run, --backfill N)
  gmail_client.py    # auth, history sync, fetch, ensure/apply labels
  classifier.py      # Claude call, schema, prompt assembly (rules + few-shot)
  state.py           # SQLite: cursor, decisions, corrections
  rules.md           # your triage rules (plain English)
  config.toml        # model, label names, poll interval, confidence threshold
  tests/
    golden.jsonl     # hand-labeled eval set
    eval.py          # confusion matrix + precision/recall
  .gitignore         # credentials.json, token.json, *.db
  requirements.txt   # google-api-python-client, google-auth-oauthlib, anthropic
```

## 10. Phased roadmap (each phase has a pass/fail check)

| Phase | Build | Done when |
|---|---|---|
| **0. Auth** | OAuth flow, cache token | Prints subjects of 5 most recent emails |
| **1. Classify one** | `classifier.py` structured call | Prints valid JSON (category + flags) for one email |
| **2. Labels** | Create `AI/*`, apply to 10-email backfill | Labels visible in Gmail on those threads |
| **3. Incremental** | historyId + SQLite, idempotent | Re-run processes zero already-seen mail |
| **4. Schedule** | Task Scheduler, 5-min, log file | Runs unattended 1h, clean log |
| **5. Personalize** | Harvest corrections → few-shot | A misclassified example flips correct |
| **6. (opt) Digest** | Daily summary of Action items | One digest/day arrives |
| **7. (opt) MCP** | Gmail MCP in Claude Desktop | Can ask Claude to draft replies to Action items interactively |

Phases 0–4 = working product. 5–7 = polish.

## 11. Prerequisite you must do (one-time, ~6 clicks, needs your Google login)

1. console.cloud.google.com → create project "email-classifier".
2. Enable the **Gmail API**.
3. OAuth consent screen → External → add yourself as a **test user**.
4. Credentials → Create **OAuth client ID** → **Desktop app**.
5. Download JSON → save as `credentials.json` in the project root.
6. First `classify.py` run opens a browser once to grant `gmail.modify`.

## 12. Open questions / future

- Threads vs. messages: classify per-message first; thread-level rollup is a later refinement.
- Auto-archive Junk / draft forwards: deferred (you chose label-only). Easy to enable later.
- Real-time push (Pub/Sub) + cloud hosting: only if 5-min latency or "PC must be off" ever matters.
- Local model for full privacy: only if sending bodies to the API becomes a concern.
```

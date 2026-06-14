# Multi-Tenant Hosted Email Classifier — Design Spec

> Turn the existing single-user, local Gmail triage agent into a hosted web app that up to
> ~100 invited users can sign into with Google and use on their own inbox. Decisions locked
> 2026-06-13.

## 1. Goal & scope

**Goal:** Anyone the owner invites can visit a website, sign in with Google, set their triage
rules in a form, and have `AI/*` labels appear automatically in their own Gmail — the same
value the local app already delivers, but multi-tenant and hosted.

**Target scale:** Friends / portfolio. Up to **100 users**, all added as test users on the
owner's Google Cloud project. The app stays in OAuth **Testing** publishing status.

### Locked decisions

| Decision | Choice | Why |
|---|---|---|
| Audience | ≤100 invited test users | Stays in OAuth Testing mode — **no Google CASA verification**, no annual fee. |
| Delivery | One hosted multi-tenant web app | A real "sign in and go" product; the classification core is reused almost unchanged. |
| Backend | **FastAPI** (Python 3.10+) | Reuses existing `classifier.py` / `gmail_client.py` logic directly. |
| Frontend | **Jinja2 + HTMX**, served by FastAPI | No second codebase; fastest MVP; clean enough for a portfolio. |
| Database | **Postgres** (managed) | Multi-tenant; every row keyed by `user_id`. |
| Data layer | `psycopg` (v3) + plain SQL + numbered migrations | Honors the existing stdlib-first, raw-SQL style of `state.py`. |
| Worker | Scheduled job (~10 min) looping active users | Matches today's Task Scheduler model; Gmail push is overkill at this scale. |
| Hosting | **Render** (Web Service + Cron Job + managed Postgres). Railway is a drop-in alt. | Primitives map 1:1 to our architecture; fastest path to a live link. |
| Cost model | Owner pays Anthropic; per-user daily cap | Approach B. Bring-your-own-key is deferred, not designed out. |
| Action level | **Label-only** (unchanged invariant) | Reversible; never sends, deletes, or archives. Scope stays `gmail.modify`. |

### Non-goals (explicitly out of scope for this spec)

- Google restricted-scope verification / CASA (only needed for >100 public users).
- Gmail push (Pub/Sub `users.watch`) — deferred; polling is sufficient for ≤100 users.
- Billing, paid tiers, bring-your-own-key UI.
- Chrome extension or Gmail Add-on UI injection (labels show up in native Gmail already).
- A mobile app.

## 2. The hard constraint this design is built around: 7-day token expiry

In OAuth **Testing** publishing status, Google **expires refresh tokens 7 days after issuance**.
For an unattended background worker this means **every user must re-authorize weekly**. There is
no workaround short of full verification. The design therefore treats token expiry as a normal,
expected event, not an error:

- The worker's per-user refresh attempt is wrapped; on failure (expired or revoked) the user is
  flagged `needs_reconnect` and **skipped**, never crashing the cycle.
- On next login the user sees a "Reconnect Gmail" banner; one click re-runs consent.
- (Phase 4+) An optional weekly email nudges users whose tokens are about to lapse.

## 3. Architecture

```
Browser ──HTTPS──► FastAPI Web Service ──► Postgres ◄── Background Cron Worker ──► Gmail API
                     │  - Google OAuth login + gmail.modify grant      (every ~10 min,    + Claude API
                     │  - Rules UI (Jinja+HTMX)                         loop active users) (per-user creds)
                     │  - Dry-run preview, connection status
                     └─ session cookie
```

Three new pieces wrap the existing brain:

1. **Web service (FastAPI):** OAuth login/callback, session, rules form, connection status,
   dry-run preview ("classify my last 10 and show me").
2. **Postgres (multi-tenant):** users, encrypted OAuth tokens, per-user rules, decisions,
   corrections, sync cursor — all keyed by `user_id`.
3. **Background worker (Render Cron, ~10 min):** loops active users, calls `run_cycle(user)`.

### Reused almost as-is

- `classifier.py` — **unchanged**; rules text comes from the DB instead of a file.
- Label-mapping (`map_to_labels`, `primary_category`) and the few-shot correction loop.
- The *shape* of all `gmail_client` calls (sync, fetch, ensure/apply labels).

### Refactored

- `gmail_client.get_service()` → accepts **per-user credentials loaded from the DB**, not a local
  `token.json`. One shared OAuth **client** (the app's `credentials.json`, stored as a secret),
  many per-user **tokens**.
- `state.py` → **Postgres**, every query scoped by `user_id`; gains `users` + `oauth_tokens`.
- `classify.run_cycle()` → **`run_cycle(user)`**, invoked in a loop by the worker.

## 4. Data model (Postgres)

```sql
CREATE TABLE users (
  id            BIGSERIAL PRIMARY KEY,
  google_sub    TEXT UNIQUE NOT NULL,        -- stable Google account id
  email         TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'active', -- active | needs_reconnect | paused
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE oauth_tokens (
  user_id       BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  enc_refresh   BYTEA NOT NULL,              -- Fernet-encrypted refresh token
  scopes        TEXT NOT NULL,
  issued_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE user_rules (
  user_id       BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  name          TEXT, role TEXT,
  vip_contacts  TEXT,    -- newline list: family/boss/VIP senders -> always Action+important
  always_junk   TEXT,    -- newline list of senders/domains
  extra_rules   TEXT,    -- free-text prose, appended to the prompt
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE sync_state (
  user_id          BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  last_history_id  TEXT
);

CREATE TABLE decisions (
  user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  msg_id  TEXT NOT NULL,
  thread_id TEXT, classified_at TIMESTAMPTZ, subject TEXT, sender TEXT,
  category TEXT, urgent BOOL, important BOOL, confidence REAL, reason TEXT,
  applied_label TEXT, model TEXT,
  PRIMARY KEY (user_id, msg_id)
);

CREATE TABLE corrections (
  user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  msg_id  TEXT NOT NULL,
  predicted_label TEXT, actual_label TEXT, subject TEXT, sender TEXT,
  noticed_at TIMESTAMPTZ,
  PRIMARY KEY (user_id, msg_id)
);
```

The three original tables are preserved, now `(user_id, ...)`-keyed. `user_rules` is the
structured replacement for `rules.md`, assembled into the same system prompt the app uses today.

## 5. OAuth & session flow

One Google consent does double duty — **login identity + Gmail grant** — in a single screen.

1. User clicks "Sign in with Google" → standard web OAuth (Authlib/google-auth-oauthlib),
   scopes `openid email https://www.googleapis.com/auth/gmail.modify`, `access_type=offline`,
   `prompt=consent`.
2. Callback: exchange code → identity (`sub`, `email`) + refresh token.
3. Upsert `users`; **encrypt** the refresh token (Fernet, key from `APP_ENCRYPTION_KEY` env) →
   `oauth_tokens`. Set a signed session cookie (Starlette `SessionMiddleware`).
4. Worker loads + decrypts the refresh token per user to build a Gmail service.

## 6. Security

- **Token custody is the central liability.** Refresh tokens grant full mailbox modify access.
  They are encrypted at rest (Fernet/AES) and **never logged or rendered**. `APP_ENCRYPTION_KEY`
  and the app `credentials.json` live in the host's secret store, not the repo.
- **Label-only invariant carried over:** scope is exactly `gmail.modify`; the code never calls
  send/delete/archive. (Mirrors the existing hard invariant.)
- **Per-user isolation:** every query is `user_id`-scoped; no endpoint returns another user's data.
- **Session:** signed, HTTP-only, `Secure` cookies; CSRF protection on state-changing forms.
- **Cost-abuse guard:** per-user daily classification cap (config) so a runaway loop can't rack
  up API spend.
- A short **privacy note** page states what's accessed (subject/sender/body of new mail, sent to
  Anthropic for classification, not used for training) and how to revoke.

## 7. Classification (reused, per-user)

Unchanged from the existing app: one prompt-cached Claude Haiku call, forced `classify_email`
tool-use returning `{category, urgent, important, confidence, reason}`; label derived in code
(`confidence < 0.6` or `category=review` → `AI/Review`). The only difference: `rules_text` is
assembled from that user's `user_rules` row + their recent corrections (few-shot), instead of a
local `rules.md`. The golden-set eval harness and the `Junk→Info` tuning work carry over and run
per user.

## 8. Per-user customization (rules UI)

`rules.md` becomes an onboarding/settings form (Jinja + HTMX):

- **Who I am:** name, role.
- **VIP contacts:** newline list → always Action + important.
- **Always junk:** newline list of senders/domains.
- **Extra rules:** free-text prose box (escape hatch for anything structured fields miss).

Submitting assembles these into the same prompt block the app uses now. A "Preview on my last 10
emails" button runs a dry-run classification and renders the results inline — the user tunes
rules before any label is applied.

## 9. Background worker

A Render Cron Job (~every 10 min) runs `worker.py`:

```
for user in users where status = 'active':
    try:
        creds = decrypt + refresh(user's token)      # 7-day expiry handled here
        run_cycle(user, creds)                        # existing per-user pipeline
    except TokenExpiredOrRevoked:
        mark user.status = 'needs_reconnect'; continue
    except TransientError:
        log; continue                                 # idempotent — safe next tick
```

Idempotency and the historyId cursor logic are unchanged, just per-user. A dead token flags one
user and never blocks the rest.

## 10. Deployment (Render)

- **Web Service:** FastAPI app (`uvicorn`). Public URL = the OAuth redirect target.
- **Cron Job:** `python worker.py`, schedule `*/10 * * * *`.
- **Managed Postgres:** connection string via env.
- **Secrets (env):** `DATABASE_URL`, `ANTHROPIC_API_KEY`, `APP_ENCRYPTION_KEY`,
  `GOOGLE_OAUTH_CLIENT` (the app credentials.json contents), `SESSION_SECRET`.
- **Google Cloud:** OAuth consent screen = Testing; redirect URI = the Render web URL; up to 100
  test users added by email.

## 11. Phased roadmap

| Phase | Build | Done when |
|---|---|---|
| **1. Auth + preview** | FastAPI, Google sign-in, encrypted token storage, dry-run preview (classify last 10, show on screen — no labeling, no worker) | An invited friend signs in and sees their inbox classified in the browser |
| **2. Rules + labels** | `user_rules` form, prompt assembly from DB, apply real `AI/*` labels | Friend sets rules, labels appear in their Gmail |
| **3. Worker** | Cron worker looping active users, per-user cursor, idempotent, token-expiry → `needs_reconnect` + reconnect banner | Labels keep appearing unattended; an expired token doesn't crash the cycle |
| **4. Learn + nudge** | Per-user corrections/few-shot; optional digest + weekly reconnect email | Re-filing teaches the system per user |
| **5. Polish + deploy** | Per-user cost caps, privacy page, UI polish, live on Render | Shareable link an invited friend can actually use |

Phases 1–3 are the real product. 4–5 are polish.

## 12. Testing

- **Carry over:** `tests/test_mapping.py` (offline label logic) and the golden-set `eval.py`
  (now runnable per a rules payload).
- **New unit tests:** token encrypt/decrypt round-trip; OAuth callback upsert; `needs_reconnect`
  transition on a simulated expired token; per-user data isolation (user A never sees user B).
- **Manual:** two real Google test accounts to prove multi-tenancy end-to-end before inviting.

## 13. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Holding others' Gmail tokens (breach impact) | Encrypt at rest; never log; secrets in host store; minimal scope (`gmail.modify`). |
| 7-day re-auth annoyance | Designed-for, not an error; reconnect banner + (P4) email nudge. |
| Runaway API cost across users | Per-user daily cap; Haiku + prompt caching keeps per-email cost ~cents. |
| 100-user ceiling reached | That's the Testing-mode limit by design; growth past it = the separate verification project. |
| Worker crash on one bad user | Per-user try/except; idempotent cycle; failures isolated. |

## 14. Open questions / future

- Bring-your-own-Anthropic-key (removes owner cost) — deferred, slots into `user_rules`/settings.
- Gmail push (`users.watch` + Pub/Sub) if 10-min latency ever matters.
- Verification + Production publishing if it outgrows 100 users.
- Thread-level (vs per-message) classification — carried over open question from the local app.

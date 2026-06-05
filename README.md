# Email Classifier

Local Gmail triage agent. Polls your inbox, classifies new mail with the Claude API into one
of four labels, and applies it. **Label-only** — never deletes or sends.

| Label | Meaning |
|---|---|
| `AI/Junk` | no useful value |
| `AI/Info` | useful, but no action needed |
| `AI/Action` | you need to do something |
| `AI/Review` | uncertain or risky — look before filing |

`urgent` and `important` are captured internally as metadata (they refine the digest and can
inform the label) but are not separate labels.

Architecture and rationale: see [`PLAN.md`](PLAN.md).

## Setup

### 1. Install
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Google Cloud OAuth client (one-time, needs your Google login)
1. https://console.cloud.google.com → create a project (e.g. `email-classifier`).
2. **APIs & Services → Library →** enable **Gmail API**.
3. **OAuth consent screen →** External → add your own email as a **Test user**.
4. **Credentials → Create credentials → OAuth client ID → Application type: Desktop app**.
5. **Download JSON** and save it as `credentials.json` in this folder.

### 3. Anthropic API key
```powershell
$env:ANTHROPIC_API_KEY = "sk-ant-..."   # or set it permanently in your user env vars
```

### 4. Personalize your rules
Edit [`rules.md`](rules.md) — replace every `<placeholder>`. This is the main tuning surface.

## Run

```powershell
python classify.py --dry-run        # preview decisions on recent mail, change nothing
python classify.py --backfill 15    # classify the 15 most recent messages for real
python classify.py                  # normal incremental cycle (only new mail since last run)
python classify.py --learn          # learn from emails you re-filed by hand (corrections)
python classify.py --digest         # write digest-YYYY-MM-DD.md (last 24h, DB only)
```

First real run opens a browser once to grant `gmail.modify`, then caches `token.json`.
The normal/backfill cycle automatically injects your learned corrections as few-shot examples.

## Schedule — Phase 4

Run once, from this folder (registers a 5-min classify task + a daily learn/digest task):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1 -Minutes 5 -DailyAt 07:00
```

`ANTHROPIC_API_KEY` must be set in your **user** environment variables (not just the current
shell) so the scheduled task inherits it. Output is appended to `classify.log`.
Remove with: `Unregister-ScheduledTask -TaskName EmailClassifier,EmailClassifierDaily -Confirm:$false`.

## Evaluate quality — Phase 8

```powershell
python tests/eval.py        # accuracy + confusion matrix + per-category precision/recall
```

Edit `tests/golden.jsonl` (replace the starter rows with ~30–50 of your own real emails,
each tagged with the correct category) and run this before/after any change to `rules.md`.

## Files
| File | Role |
|---|---|
| `classify.py` | Entry point: sync → classify → label; `--learn`, `--digest` |
| `gmail_client.py` | OAuth, incremental sync, fetch, label management |
| `classifier.py` | Claude call, tool schema, label mapping, few-shot |
| `state.py` | SQLite: sync cursor, decisions, corrections |
| `rules.md` | Your plain-English triage rules |
| `config.toml` | Models, label names, thresholds |
| `scripts/` | Task Scheduler registration + run wrappers |
| `tests/` | `eval.py` (golden-set accuracy) + `test_mapping.py` |
